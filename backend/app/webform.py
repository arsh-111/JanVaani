"""Generic, session-scoped form extraction for the browser extension.

The schema comes from the web page the user is on (untrusted text), lives only for this request and never touches the
active PDF form. Rules run first; an LLM (when configured) maps the rest semantically. Every value, from rules or AI,
passes the same deterministic checks: its evidence must be copied from the transcript, choices must be one of the
page's options, numbers / dates / emails / phones must be in the evidence, and refined narrative text may only use
words the speaker said. Anything else stays unresolved and the page control is left untouched.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from . import extraction
from .burst import AFFIRMATIVE, EXPLICIT_YES, NEGATIVE, SEPARATOR, _has
from .textnorm import normalize, parse_digit_string, parse_numbers

FieldType = Literal["text", "textarea", "email", "tel", "number", "date", "url", "select", "radio", "checkbox",
                    "checkbox_group"]
CHOICE_TYPES = {"select", "radio", "checkbox_group"}
STRUCTURED = CHOICE_TYPES | {"email", "tel", "number", "date", "checkbox"}
# Words a light clean-up may add between the speaker's own words ("I have 5 years of experience in sales").
GLUE = {normalize(w) for w in ["a", "an", "the", "and", "of", "in", "at", "on", "to", "for", "with", "i", "my", "is",
                               "am", "are", "was", "have", "has", "had", "as", "it", "this", "that", "we", "our",
                               "आणि", "व", "और", "का", "की", "के", "है", "आहे"]}
STOP = GLUE | {normalize(w) for w in ["your", "you", "please", "enter", "what", "which", "do", "does", "how", "many",
                                       "select", "choose", "one", "if", "any", "optional", "required", "e", "g", "eg",
                                       "number", "type"]}
PERSON_NAME = {"name", "full", "first", "last", "given", "family", "middle", "legal", "preferred", "your", "candidate",
               "applicant", "s", "applicants", "candidates"}
YES = {"yes", "true", "y", "on", "checked"}
NO = {"no", "false", "n", "off", "unchecked"}


class WebField(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^f\d{1,3}$")  # opaque id from the extension; the DOM element never leaves the page
    label: str = Field(min_length=1, max_length=300)
    type: FieldType
    options: list[str] = Field(default_factory=list, max_length=60)
    required: bool = False
    min: float | None = None
    max: float | None = None
    maxlength: int | None = Field(default=None, ge=1)

    @field_validator("label")
    @classmethod
    def _squash(cls, v: str) -> str:
        return re.sub(r"\s+", " ", v).strip()

    @field_validator("options")
    @classmethod
    def _options(cls, v: list[str]) -> list[str]:
        if any(len(o) > 200 for o in v):
            raise ValueError("option text too long")
        return [re.sub(r"\s+", " ", o).strip() for o in v if o.strip()]


class WebFormIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fields: list[WebField] = Field(min_length=1, max_length=80)
    transcript: str = Field(min_length=1, max_length=12000)
    lang: str = Field(default="auto", pattern=r"^(auto|mr|hi|en)$")


@dataclass(frozen=True)
class Filled:
    field_id: str
    value: str | bool | list[str]
    evidence: str
    method: str  # rule | ai

    def as_dict(self) -> dict[str, Any]:
        return {"field_id": self.field_id, "value": self.value, "evidence": self.evidence, "method": self.method}


# ------------------------------------------------------------------ deterministic checks (rules and AI alike)
def _words(text: str) -> list[str]:
    return normalize(text).split()


def _grounded_words(value: str, evidence: str) -> bool:
    """Light refinement only: every word of the value was said (a Marathi/Hindi case ending may be dropped)."""
    said = _words(evidence)
    have = set(said)
    words = _words(value)
    if not [w for w in words if w not in GLUE] or len(words) > len(said) + 6:
        return False
    return all(w in have or w in GLUE or any(h.startswith(w) and len(w) >= 3 and h[len(w):] in extraction.CASE_ENDINGS
                                           for h in have) for w in words)


def _option(value: Any, options: list[str]) -> str | None:
    want = normalize(str(value))
    return next((o for o in options if normalize(o) == want), None)


def _number(value: Any, evidence: str, f: WebField) -> str | None:
    try:
        n = float(str(value).replace(",", ""))
    except ValueError:
        return None
    if n not in parse_numbers(evidence) or (f.min is not None and n < f.min) or (f.max is not None and n > f.max):
        return None
    return str(int(n)) if n.is_integer() else str(n)


def _date(value: Any, evidence: str) -> str | None:
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", str(value).strip())
    if not m:
        return None
    try:
        date(*map(int, m.groups()))
    except ValueError:
        return None
    rule = extraction._date(evidence)
    nums = parse_numbers(evidence)
    if (rule.status == "ok" and rule.value == m.group(0)) or (int(m.group(1)) in nums and int(m.group(3)) in nums):
        return m.group(0)
    return None


def _phone(value: Any, evidence: str) -> str | None:
    digits = re.sub(r"\D", "", str(value))
    return digits if 7 <= len(digits) <= 15 and digits in parse_digit_string(evidence) else None


def check(f: WebField, value: Any, evidence: str, transcript: str) -> str | bool | list[str] | None:
    """The value to put in the page control, or None when it is not proven by what was said."""
    quote = extraction.verify_span(evidence, transcript) if isinstance(evidence, str) else None
    if not quote or extraction.dont_know(quote) or value is None:
        return None
    if f.type in ("select", "radio"):
        return _option(value, f.options)
    if f.type == "checkbox_group":
        items = value if isinstance(value, list) else str(value).split("|")
        picked = [o for o in dict.fromkeys(_option(v, f.options) for v in items) if o]
        return picked if picked and len(picked) == len([v for v in items if str(v).strip()]) else None
    if f.type == "checkbox":
        word = normalize(str(value))
        return True if word in YES else False if word in NO else None
    if not isinstance(value, str) or not value.strip():
        return None
    value = re.sub(r"\s+", " ", value).strip()
    if f.type == "number":
        return _number(value, quote, f)
    if f.type == "date":
        return _date(value, quote)
    if f.type == "email":
        spoken = extraction._email(quote)
        return value.lower() if spoken.status == "ok" and spoken.value == value.lower() else None
    if f.type == "tel":
        return _phone(value, quote)
    if f.maxlength and len(value) > f.maxlength:
        return None  # cutting a sentence would change what was said
    if f.type == "url":
        bare = re.sub(r"^https?://|^www\.", "", value.lower())
        return value if _grounded_words(re.sub(r"[./:_-]+", " ", bare), extraction._spoken_at(quote).replace(".", " ")
                                        .replace("/", " ").replace("slash", " ")) else None
    return value if _grounded_words(value, quote) else None


# ------------------------------------------------------------------ rules first
def _clauses(transcript: str) -> list[str]:
    out, start = [], 0
    for m in list(SEPARATOR.finditer(transcript)) + [None]:
        end = m.start() if m else len(transcript)
        if (part := transcript[start:end].strip()):
            out.append(part)
        start = m.end() if m else end
    return out


def _label_words(f: WebField) -> set[str]:
    return {w for w in _words(f.label) if w not in STOP and len(w) >= 3 and not w.isdecimal()}


def _after_label(clause: str, words: set[str]) -> str:
    """The words after the last label word, without the copula: "my full name is Priya Shah" -> "Priya Shah"."""
    raw = clause.split()
    last = max((i for i, w in enumerate(raw) if normalize(w) in words), default=-1)
    rest = raw[last + 1:]
    while rest and normalize(rest[0]) in {"is", "are", "was", "as", "=", "-", ":", "आहे", "है"}:
        rest = rest[1:]
    return " ".join(rest).strip(" ,.:;-")


def _rule_value(f: WebField, clause: str, labelled: bool) -> Any:
    if f.type in ("select", "radio", "checkbox_group"):
        hits = [o for o in f.options if f" {normalize(o)} " in f" {normalize(clause)} "]
        if f.type == "checkbox_group":
            return hits or None
        return hits[0] if len(hits) == 1 else None
    if not labelled:
        return None
    if f.type == "checkbox":
        norm = normalize(clause)
        return False if _has(norm, NEGATIVE) else True if _has(norm, EXPLICIT_YES | AFFIRMATIVE) else None
    if f.type == "number":
        nums = sorted(set(parse_numbers(clause)))
        return f"{nums[0]:g}" if len(nums) == 1 else None
    if f.type == "date":
        rule = extraction._date(clause)
        return rule.value if rule.status == "ok" else None
    if f.type == "text" and "name" in _words(f.label) and set(_words(f.label)) <= PERSON_NAME:
        rule = extraction._name({}, clause)
        return rule.value if rule.status == "ok" and rule.meta.get("name_check") == "ok" else None
    if f.type in ("text", "url") and "?" not in f.label:  # narrative / question-shaped answers need the AI step
        return _after_label(clause, _label_words(f)) or None
    return None


def _spoken_phone(clause: str) -> str | None:
    digits = parse_digit_string(clause)
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    return digits if len(digits) == 10 else None


def rules(form: WebFormIn) -> tuple[dict[str, Filled], set[str]]:
    """(values the rules prove, fields they found conflicting answers for)."""
    by_id = {f.id: f for f in form.fields}
    found: dict[str, list[tuple[Any, str]]] = {}
    clauses = _clauses(form.transcript)
    # Unlabelled but unmistakable: the only email / phone field gets the only email / phone number said.
    for kind, finder in (("email", lambda c: extraction._email(c).value), ("tel", _spoken_phone)):
        targets = [f for f in form.fields if f.type == kind]
        if len(targets) == 1:
            for clause in clauses:
                if (v := finder(clause)):
                    found.setdefault(targets[0].id, []).append((v, clause))
    for clause in clauses:
        cw = set(_words(clause))
        scores = {f.id: len(_label_words(f) & cw) for f in form.fields if f.type not in ("email", "tel")}
        best = max(scores.values(), default=0)
        labelled = [fid for fid, s in scores.items() if s and s == best]
        for fid in labelled if len(labelled) == 1 else []:
            if (v := _rule_value(by_id[fid], clause, True)) is not None:
                found.setdefault(fid, []).append((v, clause))
        if not labelled:  # "I am female": an option only one choice field offers
            hits = [f for f in form.fields if f.type in CHOICE_TYPES and _rule_value(f, clause, False)]
            if len(hits) == 1:
                found.setdefault(hits[0].id, []).append((_rule_value(hits[0], clause, False), clause))
    out, conflicts = {}, set()
    for fid, pairs in found.items():
        values = {str(v) for v, _ in pairs}
        if len(values) > 1:
            conflicts.add(fid)
            continue
        value, clause = pairs[-1]
        if (checked := check(by_id[fid], value, clause, form.transcript)) is not None:
            out[fid] = Filled(fid, checked, clause, "rule")
    return out, conflicts


# ------------------------------------------------------------------ the bounded AI step, then merge
async def extract_form(form: WebFormIn, llm: Any) -> dict[str, Any]:
    by_id = {f.id: f for f in form.fields}
    ruled, conflicts = rules(form)
    ai: dict[str, Filled] = {}
    payload = [{"field_id": f.id, "question": f.label, "type": f.type, **({"options": f.options} if f.options else {})}
               for f in form.fields]
    items = await llm.extract_webform(payload, form.transcript, form.lang)
    if items is not None:
        seen: dict[str, int] = {}
        for item in items:
            seen[item.get("field_id", "")] = seen.get(item.get("field_id", ""), 0) + 1
        for item in items:
            fid = item.get("field_id")
            if fid not in by_id or seen[fid] != 1:  # unknown or answered twice: not trusted
                continue
            if (checked := check(by_id[fid], item.get("value"), item.get("evidence", ""), form.transcript)) is not None:
                ai[fid] = Filled(fid, checked, extraction.verify_span(item["evidence"], form.transcript) or "", "ai")
    results: dict[str, Filled] = {}
    for f in form.fields:
        r, a = ruled.get(f.id), ai.get(f.id)
        if f.id in conflicts:
            continue
        if f.type in STRUCTURED and r and a and r.value != a.value:
            conflicts.add(f.id)  # rules and AI disagree on a structured answer: leave it to the person
        elif f.type in STRUCTURED:
            results[f.id] = r or a  # type: ignore[assignment]
        else:
            results[f.id] = a or r  # type: ignore[assignment]
    filled = [v.as_dict() for v in results.values() if v]
    done = {v["field_id"] for v in filled}
    return {"results": filled, "unresolved": [f.id for f in form.fields if f.id not in done],
            "ambiguous": sorted(conflicts), "ai": items is not None}
