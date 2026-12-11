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
    options: list[str] = Field(default_factory=list, max_length=1000)  # country (~250) and district (~780) lists
    required: bool = False
    min: float | None = None
    max: float | None = None
    maxlength: int | None = Field(default=None, ge=1)
    filled: bool = False  # the control already has an answer (its value never leaves the page)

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
    # live filling: the phrase before this one, already applied. It only gives meaning to a short correction
    # ("Sorry, 4."); nothing in it is filled again.
    context: str = Field(default="", max_length=2000)
    lang: str = Field(default="auto", pattern=r"^(auto|mr|hi|en)$")


@dataclass(frozen=True)
class Action:
    """One change for the page: populate an empty field, correct / replace / append to / clear an answered one, or
    undo JanVaani's previous recording. Applied in transcript order (pos)."""
    op: str
    field_id: str | None
    value: str | bool | list[str] | None
    evidence: str
    method: str  # rule | ai
    pos: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {"op": self.op, "field_id": self.field_id, "value": self.value, "evidence": self.evidence,
                "method": self.method}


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
        # the matched words lose their dots ("x@gmail com"): read the evidence itself when it was said exactly
        spoken = extraction._email(evidence if evidence.lower() in transcript.lower() else quote)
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


# ------------------------------------------------------------------ conversational intent (deterministic cue phrases)
OVERWRITE = {"correct", "replace"}
APPENDABLE = {"text", "textarea", "checkbox_group"}
_W = r"\wऀ-ॿ"


def _cues(text: str) -> frozenset[str]:
    return frozenset(normalize(p) for p in text.split("|"))


# Most specific first. Only these turn an answer into a change of an answered field; the AI never decides it.
CUES = {
    "undo": _cues("undo|undo that|undo the last change|revert|revert that|revert the last change|अनडू|पूर्ववत करा|"
                  "मागचा बदल रद्द करा|मागचं रद्द कर|शेवटचा बदल रद्द करा|पिछला बदलाव वापस लो|आखिरी बदलाव वापस लो|"
                  "पहले जैसा करो"),
    "clear": _cues("remove the answer|remove my answer|remove the answer to|clear the answer|clear my answer|"
                   "delete the answer|delete my answer|erase the answer|leave it blank|leave blank|make it blank|"
                   "उत्तर काढून टाका|काढून टाका|पुसून टाका|रिकामं ठेवा|रिकामे ठेवा|जवाब हटा दो|उत्तर हटा दो|हटा दो|"
                   "मिटा दो|खाली छोड़ दो"),
    # "change my / the / it", not a bare "change": "I want a career change" is an answer, not a command
    "replace": _cues("replace|replace my|change my|change the|change it|change that|change it to|update my|update the|"
                     "बदला|बदलून टाका|बदल दो|बदलें|बदलो|बदल दीजिए"),
    "append": _cues("also mention|also add|also write|also include|add that|please add|in addition|additionally|"
                    "हे पण लिहा|हेही लिहा|आणखी लिहा|हे पण जोडा|और भी लिखो|यह भी लिखो|भी जोड़ो|भी जोड़ दो|इसके अलावा"),
    "correct": _cues("actually|sorry|i mean|i meant|make that|correction|no wait|wait no|not that|म्हणजे|नाही नाही|"
                     "चुकलं|चुकून|सॉरी|माफ करा|मतलब|नहीं नहीं|गलती से|असल में|दरअसल"),
}
FILLERS = _cues("no|wait|ok|okay|um|uh|so|oh|नाही|नहीं|हां|हो|अरे|बरं|अच्छा")
ALL_CUES = sorted({p for ps in CUES.values() for p in ps}, key=len, reverse=True)
CUE_WORDS = {w for p in ALL_CUES for w in p.split()} | FILLERS


def intent(text: str) -> str:
    """populate | correct | append | replace | clear | undo for one clause."""
    norm = normalize(text)
    return next((op for op, phrases in CUES.items() if _has(norm, phrases)), "populate")


def _strip_cues(text: str) -> str:
    for p in ALL_CUES:
        text = re.sub(rf"(?<![{_W}]){re.escape(p)}(?![{_W}])", " ", text, flags=re.I)
    return re.sub(r"\s+", " ", text).strip(" ,.;:-")


@dataclass(frozen=True)
class Span:
    start: int
    end: int
    op: str


def spans(transcript: str) -> list[Span]:
    """Clauses with their intent. A clause that is only a cue ("Actually," / "नाही नाही,") lends it to the next one."""
    raw, start = [], 0
    for m in list(SEPARATOR.finditer(transcript)) + [None]:
        end = m.start() if m else len(transcript)
        part = transcript[start:end]
        if part.strip():
            lead = len(part) - len(part.lstrip())
            raw.append((start + lead, start + len(part.rstrip())))
        start = m.end() if m else end
    out: list[Span] = []
    pending: Span | None = None
    for s, e in raw:
        op = intent(transcript[s:e])
        if pending:
            s, op = pending.start, op if op != "populate" else pending.op
        if op not in ("populate", "undo") and set(_words(transcript[s:e])) <= CUE_WORDS:
            pending = Span(s, e, op)
            continue
        out.append(Span(s, e, op))
        pending = None
    return out


# ------------------------------------------------------------------ rules first
def _label_words(f: WebField) -> set[str]:
    return {w for w in _words(f.label) if w not in STOP and len(w) >= 3 and not w.isdecimal()}


def _after_label(clause: str, words: set[str]) -> str:
    """The words after the last label word, without the copula: "my full name is Priya Shah" -> "Priya Shah"."""
    raw = clause.split()
    last = max((i for i, w in enumerate(raw) if normalize(w) in words), default=-1)
    rest = raw[last + 1:]
    # "my phone number is X" on a box labelled "Phone": the label's own trailing noun is not part of the answer
    while rest and normalize(rest[0]) in {"is", "are", "was", "as", "=", "-", ":", "to", "with", "into", "आहे", "है",
                                          "number", "no", "num", "id", "name", "address", "url", "link", "handle"}:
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
    if f.type == "text" and {"phone", "mobile", "contact", "whatsapp"} & set(_words(f.label)):
        return _spoken_phone(clause)
    if f.type in ("text", "url") and "?" not in f.label:  # narrative / question-shaped answers need the AI step
        return _after_label(clause, _label_words(f)) or None
    return None


def _spoken_phone(clause: str) -> str | None:
    digits = parse_digit_string(clause)
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    return digits if len(digits) == 10 else None


# ------------------------------------------------------------------ long answers (essay boxes)
QUESTION_WORDS = _cues("question|answer|प्रश्न|प्रश्नाचं|प्रश्नाचे|उत्तर|सवाल|जवाब")
ORDINALS = {i: _cues(words) for i, words in enumerate([
    "first|1st|one|1|पहिला|पहिल्या|पहला|पहले",
    "second|2nd|two|2|दुसरा|दुसऱ्या|दूसरा|दूसरे",
    "third|3rd|three|3|तिसरा|तिसऱ्या|तीसरा|तीसरे",
    "fourth|4th|four|4|चौथा|चौथ्या|चौथे",
    "fifth|5th|five|5|पाचवा|पाचव्या|पांचवां|पांचवे"])}


def _long(f: WebField) -> bool:
    return f.type == "textarea" or (f.type == "text" and "?" in f.label)


def _opens(clause: str, longs: list[WebField]) -> WebField | None:
    """The essay box a clause points at: "for the second question" / "question 2" (page order), or "for the
    simulation question" when exactly one long question shares the most words with what was said."""
    words = _words(clause)
    marks = [i for i, w in enumerate(words) if w in QUESTION_WORDS]
    if not marks:
        return None
    near = set(words[max(0, marks[0] - 2):marks[0] + 3])
    picked = [i for i, ws in ORDINALS.items() if near & ws and i < len(longs)]
    if len(picked) == 1:
        return longs[picked[0]]
    scores = {f.id: len(_label_words(f) & set(words)) for f in longs}
    best = max(scores.values(), default=0)
    top = [f for f in longs if best and scores[f.id] == best]
    return top[0] if len(top) == 1 else None


def _after_mark(clause: str) -> int:
    """Where the answer starts inside the clause that names the question: after its last question word."""
    raw = list(re.finditer(r"\S+", clause))
    last = max((i for i, m in enumerate(raw) if normalize(m.group()) in QUESTION_WORDS), default=-1)
    rest = raw[last + 1:]
    while rest and (normalize(rest[0].group()) in set().union(*ORDINALS.values()) or not normalize(rest[0].group())):
        rest = rest[1:]  # "Question 2: ..." / "question number two -"
    return rest[0].start() if rest else len(clause)


def long_answers(form: WebFormIn, t: str, parts: list[Span], offset: int) -> tuple[dict[str, list[tuple[Any, Span]]],
                                                                                   dict[int, str]]:
    """Essay answers: everything said after naming a long question, until another question or a short field is
    named. Rules only take it when the question was named clearly; otherwise the AI step may still map it.
    A long answer continued from the previous phrase (live filling) is appended from this phrase on.
    Returns the answers per field and, for every clause used, the field it went to."""
    longs = [f for f in form.fields if _long(f)]
    shorts = [f for f in form.fields if not _long(f)]
    found: dict[str, list[tuple[Any, Span]]] = {}
    used: dict[int, str] = {}
    i = 0
    while i < len(parts):
        s = parts[i]
        target = _opens(t[s.start:s.end], longs) if s.op not in ("undo", "clear") else None
        if not target:
            i += 1
            continue
        j = i + 1
        while j < len(parts) and parts[j].op not in ("undo", "clear"):
            text = t[parts[j].start:parts[j].end]
            if _opens(text, longs) or any(_label_words(f) & set(_words(text)) for f in shorts):
                break
            j += 1
        start, end = s.start + _after_mark(t[s.start:s.end]), parts[j - 1].end
        op = s.op
        if start < offset <= end:  # named in the previous phrase: only the new words, added to what is there
            start, op = offset, "append"
        value = t[start:end].strip(" ,.;:-")
        if value and end > offset:
            found.setdefault(target.id, []).append((value, Span(start, end, op)))
        used.update(dict.fromkeys(range(i, j), target.id))
        i = j
    return found, used


AMBIGUOUS = "ambiguous"


def _resolve(entries: list[tuple[Any, Span]]) -> list[tuple[str, Any, Span]] | str:
    """One field's answers in one recording -> its actions. Two different answers stand only if the later one is
    a clear correction ("three years ... actually, make that four"); otherwise the field stays unresolved."""
    sets = [(v, s) for v, s in entries if s.op not in ("append", "clear")]
    out: list[tuple[str, Any, Span]] = []
    if sets:
        if len({str(v) for v, _ in sets}) > 1 and sets[-1][1].op not in OVERWRITE:
            return AMBIGUOUS
        v, s = sets[-1]
        out.append((s.op if s.op in OVERWRITE else "populate", v, s))
    after = sets[-1][1].start if sets else -1
    out += [("append", v, s) for v, s in entries if s.op == "append" and s.start > after]
    clears = [s for _, s in entries if s.op == "clear"]
    if clears and clears[-1].start > max((s.start for _, _, s in out), default=-1):
        return [("clear", None, clears[-1])]
    return out


def rules(form: WebFormIn, t: str, offset: int = 0) -> tuple[dict[str, list[Action]], set[str], list[Action], set[int]]:
    """(actions the rules prove per field, fields with conflicting answers, undo commands, start of every clause the
    rules answered) for transcript t."""
    by_id = {f.id: f for f in form.fields}
    found: dict[str, list[tuple[Any, Span]]] = {}
    parts = spans(t)
    undo = [Action("undo", None, None, t[s.start:s.end], "rule", s.start) for s in parts if s.op == "undo"]
    # Unlabelled but unmistakable: the only email / phone field gets the only email / phone number said.
    for kind, finder in (("email", lambda c: extraction._email(c).value), ("tel", _spoken_phone)):
        targets = [f for f in form.fields if f.type == kind]
        if len(targets) == 1:
            for s in parts:
                if s.op not in ("undo", "clear") and (v := finder(t[s.start:s.end])):
                    found.setdefault(targets[0].id, []).append((v, s))
    essays, used = long_answers(form, t, parts, offset)
    for fid, entries in essays.items():
        found.setdefault(fid, []).extend(entries)
    last: str | None = None  # the field the previous clause answered: "My experience is 3. Sorry, 4."
    for n, s in enumerate(parts):
        if s.op == "undo" or n in used:
            continue
        text = t[s.start:s.end]
        body = _strip_cues(text) if s.op != "populate" else text
        cw = set(_words(text))
        scores = {f.id: len(_label_words(f) & cw) for f in form.fields
                  if s.op == "clear" or (f.type not in ("email", "tel") and not _long(f))}  # essays: long_answers
        best = max(scores.values(), default=0)
        labelled = [fid for fid, n in scores.items() if n and n == best]
        target = labelled[0] if len(labelled) == 1 else last if not labelled and s.op in OVERWRITE else None
        if target and s.op == "clear":
            found.setdefault(target, []).append((None, s))
        elif target:
            if (v := _rule_value(by_id[target], body, True)) is not None:
                found.setdefault(target, []).append((v, s))
            if labelled or v is not None:
                last = target
        elif not labelled:  # "I am female": an option only one choice field offers
            hits = [f for f in form.fields if f.type in CHOICE_TYPES and _rule_value(f, body, False)]
            if len(hits) == 1:
                found.setdefault(hits[0].id, []).append((_rule_value(hits[0], body, False), s))
                last = hits[0].id
    out: dict[str, list[Action]] = {}
    conflicts: set[str] = set()
    for fid, entries in found.items():
        resolved = _resolve(entries)
        if resolved == AMBIGUOUS:
            conflicts.add(fid)
            continue
        actions = []
        for op, value, s in resolved:
            evidence = t[s.start:s.end]
            checked = None if op == "clear" else check(by_id[fid], value, evidence, t)
            if op == "clear" or checked is not None:
                actions.append(Action(op, fid, checked, evidence, "rule", s.start))
        if actions:
            out[fid] = actions
    answered = {a.pos for acts in out.values() for a in acts} | {s.start for s in parts if s.op == "undo"}
    answered |= {parts[n].start for n, fid in used.items() if fid in out}
    return out, conflicts, undo, answered


def _gate(f: WebField, actions: list[Action]) -> list[Action]:
    """Answered fields only change on a clear command; empty fields are simply populated. Plain answers never
    overwrite, append only works on text and checkbox lists, and clearing an empty field does nothing."""
    out: list[Action] = []
    has_value = f.filled
    for a in actions:
        if a.op == "clear":
            if has_value:
                out, has_value = [a], False
            continue
        if a.op == "append" and has_value and f.type not in APPENDABLE:
            continue
        if a.op in SETTING_OPS and has_value and a.op not in OVERWRITE:
            continue  # a plain answer never overwrites
        if not has_value:
            a = Action("populate", a.field_id, a.value, a.evidence, a.method, a.pos)
        out.append(a)
        has_value = True
    return out


SETTING_OPS = {"populate", "correct", "replace"}


# ------------------------------------------------------------------ the bounded AI step, then merge
async def extract_form(form: WebFormIn, llm: Any) -> dict[str, Any]:
    ctx = form.context.strip()
    t = f"{ctx}\n{form.transcript}" if ctx else form.transcript
    offset = len(ctx) + 1 if ctx else 0  # actions only from the new phrase
    by_id = {f.id: f for f in form.fields}
    ruled, conflicts, undo, answered = rules(form, t, offset)
    parts = [s for s in spans(t) if s.op != "undo"]
    ai: dict[str, Action] = {}
    payload = [{"field_id": f.id, "question": f.label, "type": f.type, **({"options": f.options} if f.options else {}),
                **({"filled": True} if f.filled else {})} for f in form.fields]
    # every clause of the new phrase already answered by the rules: the AI could only agree, so don't wait for it
    fresh = [s for s in spans(t) if s.end > offset]
    covered = bool(fresh) and not conflicts and all(s.start in answered for s in fresh)
    items = None if covered else await llm.extract_webform(payload, t, form.lang)
    if items is not None:
        seen: dict[str, int] = {}
        for item in items:
            seen[item.get("field_id", "")] = seen.get(item.get("field_id", ""), 0) + 1
        for item in items:
            fid, value = item.get("field_id"), item.get("value")
            quote = extraction.verify_span(item.get("evidence", ""), t) if isinstance(item.get("evidence"), str) else None
            if fid not in by_id or seen[fid] != 1 or not quote:  # unknown, answered twice or not said: not trusted
                continue
            # the operation comes from the cue words around the evidence, never from the model
            span = next((s for s in parts if extraction.verify_span(quote, t[s.start:s.end])), None)
            if span is None and _long(by_id[fid]):  # an essay answer runs over several clauses
                span = next((Span(a.start, b.end, a.op) for k, a in enumerate(parts) for b in parts[k:]
                             if extraction.verify_span(quote, t[a.start:b.end])), None)
            if span is None:
                continue
            if span.op == "clear":
                if value in ("", None):
                    ai[fid] = Action("clear", fid, None, quote, "ai", span.start)
                continue
            if (checked := check(by_id[fid], value, quote, t)) is not None:
                ai[fid] = Action(span.op, fid, checked, quote, "ai", span.start)
    actions: list[Action] = list(undo)
    for f in form.fields:
        if f.id in conflicts:
            continue
        r, a = ruled.get(f.id, []), ai.get(f.id)
        rule_set = next((x for x in reversed(r) if x.op in SETTING_OPS), None)
        if f.type in STRUCTURED and rule_set and a and a.op in SETTING_OPS and rule_set.value != a.value:
            conflicts.add(f.id)  # rules and AI disagree on a structured answer: leave it to the person
            continue
        chosen = (r or ([a] if a else [])) if f.type in STRUCTURED else ([a] if a else r)
        actions += _gate(f, chosen)
    actions = sorted((x for x in actions if x.pos >= offset), key=lambda x: x.pos)
    done = {x.field_id for x in actions}
    return {"results": [x.as_dict() for x in actions],
            "unresolved": [f.id for f in form.fields if f.id not in done and not f.filled],
            "ambiguous": sorted(conflicts), "ai": items is not None}
