"""Deterministic rule extractor: transcript text -> typed value for ONE known question.

The conversation state (current_question_id) decides which question a transcript answers; this module
only turns the text into a value using that question's schema. It never guesses: if nothing matches the
result is status="none" and the value stays null.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field as dc_field
from datetime import date
from typing import Any

from .forms import LANGS, load_form
from .textnorm import INCH_WORDS, find_phrase, has_any, normalize, parse_digit_string, parse_numbers

CONF_EXACT = 0.95
CONF_NUMBER = 0.93
CONF_TEXT = 0.85
CONF_WEAK = 0.72

SKIP_WORDS = {normalize(w) for w in ["skip", "none", "no", "nahi", "नाही", "नहीं", "नही", "नको", "सोडा", "छोडो", "वगळा", "नाय", "nothing"]}


@dataclass
class Extraction:
    status: str  # ok | ambiguous | none | skipped
    value: Any = None
    confidence: float = 0.0
    candidates: list[Any] = dc_field(default_factory=list)
    meta: dict[str, Any] = dc_field(default_factory=dict)
    method: str = "rule"

    def as_dict(self) -> dict[str, Any]:
        return {"status": self.status, "value": self.value, "confidence": round(self.confidence, 2),
                "candidates": self.candidates, "meta": self.meta, "method": self.method}


def _synonym_entries(options: list[dict[str, Any]]) -> list[tuple[str, list[str], bool]]:
    """(option_value, phrase tokens, weak) across ALL languages: code-switching is normal."""
    out = []
    for opt in options:
        for lang in LANGS:
            for syn in opt.get("synonyms", {}).get(lang, []):
                weak = syn.startswith("*")
                toks = normalize(syn.lstrip("*")).split()
                if toks:
                    out.append((opt["value"], toks, weak))
        for lang in LANGS:  # the option label itself counts as a synonym
            lbl = opt.get("label", {}).get(lang)
            if lbl:
                out.append((opt["value"], normalize(lbl).split(), False))
    out.sort(key=lambda e: len(" ".join(e[1])), reverse=True)  # longest phrase first ("कधीच नाही" before "नाही")
    return out


def match_options(text: str, options: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
    """Return (strong_values, weak_values) in order of appearance, without overlapping spans."""
    toks = normalize(text).split()
    used: set[int] = set()
    hits: list[tuple[int, str, bool]] = []
    for value, ptoks, weak in _synonym_entries(options):
        start = find_phrase(toks, ptoks, used)
        while start is not None:
            used.update(range(start, start + len(ptoks)))
            hits.append((start, value, weak))
            start = find_phrase(toks, ptoks, used)
    hits.sort()
    strong: list[str] = []
    weak_: list[str] = []
    for _, v, w in hits:
        target = weak_ if w else strong
        if v not in target:
            target.append(v)
    return strong, weak_


def _choice(f: dict[str, Any], text: str) -> Extraction:
    strong, weak = match_options(text, f["options"])
    meta: dict[str, Any] = {}
    quals = f.get("qualifiers")
    if quals:
        qtoks = normalize(text).split()
        for qname, by_lang in quals.items():
            for lang in LANGS:
                if any(find_phrase(qtoks, normalize(w).split(), set()) is not None for w in by_lang.get(lang, [])):
                    meta.setdefault("product", [])
                    if qname not in meta["product"]:
                        meta["product"].append(qname)
    thr = f.get("numeric_threshold")
    if thr and not strong:
        nums = parse_numbers(text)
        if len(nums) == 1:
            minutes = nums[0] * (60 if has_any(text, {"hour", "hours", "तास", "घंटे", "घंटा"}) else 1)
            if has_any(text, {"day", "daily", "रोज", "दररोज", "दिन", "दिवस"}):
                minutes *= 7
            return Extraction("ok", thr["gte"] if minutes >= thr["value"] else thr["lt"], CONF_NUMBER, meta={"minutes_per_week": minutes})
    if len(strong) == 1:
        return Extraction("ok", strong[0], CONF_EXACT, meta=meta)
    if len(strong) > 1:
        return Extraction("ambiguous", None, 0.5, candidates=strong, meta=meta)
    if len(weak) == 1:
        return Extraction("ok", weak[0], CONF_WEAK, meta=meta)
    if len(weak) > 1:
        return Extraction("ambiguous", None, 0.5, candidates=weak, meta=meta)
    if meta.get("product") and f.get("qualifier_implies_use"):
        # "gutka" says they use tobacco but not how often -> ask one clarification, never guess.
        return Extraction("ambiguous", None, 0.5, candidates=[o["value"] for o in f["options"] if o["score"] > 0], meta=meta)
    return Extraction("none")


def _multi(f: dict[str, Any], text: str) -> Extraction:
    strong, weak = match_options(text, f["options"])
    vals = strong or weak
    if not vals:
        return Extraction("none")
    exclusive = {o["value"] for o in f["options"] if o.get("exclusive")}
    if len(vals) > 1 and exclusive & set(vals):
        return Extraction("ambiguous", None, 0.5, candidates=vals)
    return Extraction("ok", vals, CONF_EXACT if strong else CONF_WEAK)


def _number(f: dict[str, Any], text: str, integer: bool) -> Extraction:
    nums = parse_numbers(text)
    if not nums:
        return Extraction("none", meta={"raw": text})
    uniq = sorted(set(nums))
    if len(uniq) > 1:
        return Extraction("ambiguous", None, 0.5, candidates=[int(n) if n.is_integer() else n for n in uniq])
    n = uniq[0]
    meta: dict[str, Any] = {}
    if f.get("unit") == "cm" and has_any(text, INCH_WORDS):
        meta["converted_from_inches"] = n
        n = round(n * 2.54, 1)
    if integer:
        n = int(round(n))
    elif float(n).is_integer():
        n = int(n)
    return Extraction("ok", n, CONF_NUMBER, meta=meta)


def _text(f: dict[str, Any], text: str) -> Extraction:
    cleaned = " " + re.sub(r"[।.,!?]+", " ", text).strip() + " "
    phrases = sorted((p for lang in LANGS for p in f.get("strip_phrases", {}).get(lang, [])), key=len, reverse=True)
    for p in phrases:
        cleaned = re.sub(r"(?i)(?<=\s)" + re.escape(p) + r"(?=\s)", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" :-")
    if len(cleaned) < 2:
        return Extraction("none")
    return Extraction("ok", cleaned[:1].upper() + cleaned[1:], CONF_TEXT)


# ------------------------------------------------------------------ person names
# Fields that hold a person's name: never keep the sentence around it, never take an ASHA prompt as a name.
NAME_FIELDS = {"name", "asha_name", "mpw_anm_name"}
# Carrier phrases and fillers around a name, longest first (mr / hi / en and romanised speech).
NAME_CARRIERS = [
    "माझे पूर्ण नाव", "माझं पूर्ण नाव", "माझे नाव", "माझं नाव", "पूर्ण नाव", "माझं पूर्ण", "माझे पूर्ण", "माझा", "माझं", "माझे",
    "पूर्ण", "नाव", "मी", "आहे", "आहेत", "तर", "बरं", "हो", "ना",
    "मेरा पूरा नाम", "मेरा नाम", "पूरा नाम", "मेरा पूरा", "पूरा", "मेरा", "नाम", "मैं", "हूँ", "हूं", "है", "जी", "अच्छा", "हाँ", "हां",
    "my full name is", "my full name", "my name is", "full name is", "full name", "name is", "my name", "i am", "i'm",
    "this is", "it is", "it's", "myself", "okay", "ok", "so", "well", "yes", "ji",
    "mazha purna naav", "maza purna naav", "mazha naav", "maza naav", "majha naav", "mazha nav", "maza nav", "mera pura naam",
    "mera naam", "naav", "naam", "aahe", "hai", "mi", "main",
]
# Words that mark the ASHA speaking (greeting, starting, asking), not someone saying their name.
NOT_A_NAME = {normalize(w) for w in [
    "नमस्कार", "नमस्ते", "काय", "कसे", "कसं", "क्या", "कैसे", "सुरू", "शुरू", "करूया", "करते", "करें", "चला", "चलिए", "सांगा",
    "बताइए", "बताओ", "तुमचं", "तुमचे", "तुमचा", "तुमची", "आपका", "आपकी", "आपके", "तुम्हारा", "प्रश्न", "सवाल", "विचारते", "पूछती",
    "what", "your", "start", "begin", "tell", "please", "question", "hello", "namaskar", "namaste", "kay", "kya", "tumcha",
    "tumche", "aapka", "suru", "shuru",
]}
_NAME_TOKEN = re.compile(r"^[A-Za-zऀ-ॿ][A-Za-zऀ-ॿ.'-]*$")


def _name(f: dict[str, Any], text: str) -> Extraction:
    raw = re.sub(r"[।॥.,!:;\-]+", " ", text).strip()
    if "?" in raw or {normalize(w) for w in raw.lower().split()} & NOT_A_NAME:
        return Extraction("none")  # a question or the ASHA talking: never stored as a name
    cleaned = " " + raw.replace("?", " ") + " "
    for p in sorted(set(NAME_CARRIERS) | {p for lang in LANGS for p in f.get("strip_phrases", {}).get(lang, [])},
                    key=len, reverse=True):
        cleaned = re.sub(r"(?i)(?<=\s)" + re.escape(p) + r"(?=\s)", " ", cleaned)
    tokens = [t for t in cleaned.split() if t]
    if not tokens or any(ch.isdigit() for ch in "".join(tokens)):
        return Extraction("none")
    value = " ".join(t[:1].upper() + t[1:] for t in tokens)
    plausible = 1 <= len(tokens) <= 4 and all(_NAME_TOKEN.match(t) for t in tokens) and 2 <= len(value) <= 60
    # an odd leftover is kept but marked "needs a look" (amber), so the ASHA confirms it in review
    return Extraction("ok", value, CONF_TEXT if plausible else CONF_WEAK, meta={"name_check": "ok" if plausible else "unsure"})


def _identifier(text: str) -> Extraction:
    m = re.search(r"\b([A-Za-z]{3})\s*(\d{7})\b", text)
    if m:
        return Extraction("ok", (m.group(1) + m.group(2)).upper(), CONF_NUMBER, meta={"kind": "voter_id"})
    digits = parse_digit_string(text)
    if digits:
        kind = "aadhaar" if len(digits) == 12 else "uid"
        return Extraction("ok", digits, CONF_NUMBER, meta={"kind": kind})
    if set(normalize(text).split()) & SKIP_WORDS:
        return Extraction("skipped")
    return Extraction("none")


def _date(text: str) -> Extraction:
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", text)
    if m:
        return Extraction("ok", m.group(0), CONF_NUMBER)
    m = re.search(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})", text.translate(str.maketrans("०१२३४५६७८९", "0123456789")))
    if m:
        d, mo, y = (int(x) for x in m.groups())
        try:
            return Extraction("ok", date(y, mo, d).isoformat(), CONF_NUMBER)
        except ValueError:
            return Extraction("ok", f"{y}-{mo:02d}-{d:02d}", 0.6)  # let validation reject it
    if has_any(text, {"today", "आज"}):
        return Extraction("ok", date.today().isoformat(), CONF_EXACT)
    return Extraction("none")


def extract(field_id: str, text: str) -> Extraction:
    f = load_form()["by_id"][field_id]
    t = f["type"]
    if t in ("choice", "yesno"):
        return _choice(f, text)
    if t == "multi":
        return _multi(f, text)
    if t == "int":
        return _number(f, text, integer=True)
    if t == "number":
        return _number(f, text, integer=False)
    if t == "phone":
        digits = parse_digit_string(text)
        if digits.startswith("91") and len(digits) == 12:
            digits = digits[2:]
        return Extraction("ok", digits, CONF_NUMBER) if digits else Extraction("none")
    if t == "identifier":
        return _identifier(text)
    if t == "date":
        return _date(text)
    if t == "text":
        return _name(f, text) if field_id in NAME_FIELDS else _text(f, text)
    return Extraction("none")
