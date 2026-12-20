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

from .forms import LANGS, FormSpec, current_form
from .textnorm import INCH_WORDS, find_phrase, has_any, normalize, parse_digit_string, parse_numbers

CONF_EXACT = 0.95
CONF_NUMBER = 0.93
CONF_TEXT = 0.85
CONF_WEAK = 0.72
CONF_REJECT = 0.60
CONF_AI = 0.90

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


# ---- yes / no: how people actually say it (every Yes/No question, built-in or uploaded)
# Saying no without the word "no". "can't" / "cannot" are left out on purpose: "I can't open my mouth" answers YES
# to "difficulty in opening the mouth".
NEGATION = [normalize(p) for p in [
    "no", "not", "never", "none", "nope", "nah", "na na", "no no", "nothing", "nothing like that", "not really",
    "not at all", "i don't think so", "dont think so", "none of that", "no way",
    "नाही", "नाय", "नको", "नसतो", "नसते", "नसतं", "नसता", "नसतात", "नसत", "नाहीये", "नाहीए", "नाहिये",
    "नव्हतं", "नव्हता", "नव्हती", "नव्हते", "काही नाही", "ना ना",
    "नहीं", "नही", "कुछ नहीं", "नो", "नथिंग", "nahi", "nahin", "nai", "naahi", "nasto", "naste",
]]
# "I don't" / "he doesn't" (the whole answer), or "don't have / get / drink / smoke ..." (the asked thing is absent).
_NEG_VERB = re.compile(r"\b(?:don t|doesn t|didn t|do not|does not|did not|haven t|hasn t|hadn t|isn t|wasn t|aren t|"
                       r"won t|dont|doesnt|didnt)(?:\s+(?:have|has|had|get|gets|got|suffer|suffers|take|takes|drink|"
                       r"drinks|smoke|smokes|chew|chews|use|uses|cough|coughs|think so)\b|\s*$)")
AFFIRMATION = [normalize(p) for p in [
    "i do", "i have", "i did", "he does", "she does", "it does", "he has", "she has", "we do", "yes i do",
    "of course", "definitely", "येस",
]]
POLITE = {normalize(p) for p in ["हो", "जी", "बा", "रे", "ग", "ho", "ji"]}  # "नाही हो" = "no" said politely
TAG = {normalize(p) for p in ["ना", "na"]}  # "आहे ना" / "है ना" = "it is, isn't it": a tag, not "no"


def _says(norm: str, phrases: list[str]) -> bool:
    padded = f" {norm} "
    return any(f" {p} " in padded for p in phrases)


def _yesno(f: dict[str, Any], text: str) -> Extraction:
    """Yes / No from what people say, not only the words "yes" / "no". A clear refusal is never re-asked; a mixed
    answer ("हो ... नाही") stays ambiguous so the worker clarifies; nothing is guessed."""
    toks = normalize(text).split()
    neg_words = {w for p in NEGATION for w in p.split()}
    kept = [t for i, t in enumerate(toks) if not (i and ((t in POLITE and toks[i - 1] in neg_words)
                                                         or (t in TAG and toks[i - 1] not in neg_words | TAG)))]
    norm = " ".join(kept)
    e = _choice(f, norm)
    negated = _says(norm, NEGATION) or bool(_NEG_VERB.search(norm))
    if e.status == "ok":
        # "I don't have a cough": only a weak yes word ("have") against a clear refusal
        return Extraction("ok", "N", CONF_TEXT, meta=e.meta) if e.value == "Y" and e.confidence < CONF_EXACT and negated else e
    if e.status != "none":
        return e
    if negated:
        return Extraction("ok", "N", CONF_TEXT)
    if _says(norm, AFFIRMATION):
        return Extraction("ok", "Y", CONF_TEXT)
    return e


def _says_dont_know(f: dict[str, Any]) -> bool:
    """An option of this question is itself "don't know", so those words choose it."""
    return any(dont_know(s) for o in f.get("options", []) for s in [*o.get("label", {}).values(),
                                                                     *(x for xs in o.get("synonyms", {}).values() for x in xs)])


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


# Lead-ins around places and addresses ("I live in …", "माझं गाव …", "हम … में रहते हैं"), longest first at use.
PLACE_CARRIERS = [
    "i live in", "we live in", "i stay in", "we stay in", "i am from", "we are from", "i'm from", "my village is",
    "our village is", "my village", "our village", "my address is", "our address is", "address is", "my address",
    "we go to", "i go to", "we go", "it is in", "it is", "it's", "the name is", "its name is", "village is",
    "माझं गाव", "माझे गाव", "आमचं गाव", "आमचे गाव", "आमचा पत्ता", "माझा पत्ता", "पत्ता", "गाव", "आम्ही राहतो", "मी राहतो",
    "मी राहते", "आम्ही जातो", "मी जातो", "मी जाते", "मध्ये राहतो", "आहे", "आहेत",
    "मेरा पता", "हमारा पता", "पता है", "मेरा गाँव", "मेरा गांव", "हमारा गाँव", "हमारा गांव", "हम रहते हैं", "मैं रहता हूँ",
    "मैं रहती हूँ", "हम जाते हैं", "मैं जाता हूँ", "मैं जाती हूँ", "है", "हैं",
    "maza gaon", "mazha gaon", "amcha gaon", "mera gaon", "hamara gaon", "mera pata", "maza patta", "rahto", "rahte",
]


def _text(f: dict[str, Any], text: str) -> Extraction:
    if dont_know(text):
        return Extraction("skipped", meta={"dont_know": True})
    if "?" in text:
        return Extraction("none")  # a question (usually the ASHA asking it), not an answer
    cleaned = " " + re.sub(r"[।.,!?]+", " ", text).strip() + " "
    phrases = sorted({p for lang in LANGS for p in f.get("strip_phrases", {}).get(lang, [])} | set(PLACE_CARRIERS),
                     key=len, reverse=True)
    for p in phrases:
        cleaned = re.sub(r"(?i)(?<=\s)" + re.escape(p) + r"(?=\s)", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" :-")
    if len(cleaned) < 2:
        return Extraction("none")
    return Extraction("ok", cleaned[:1].upper() + cleaned[1:], CONF_TEXT)


# ------------------------------------------------------------------ person names
# Fields that hold a person's name (form field "kind": "person_name"): never keep the sentence around it, never
# take an ASHA prompt as a name.


def kind_of(f: dict[str, Any]) -> str:
    """The form's declared kind of a free-text field: person_name | place | facility | address | text."""
    return f.get("kind") or "text"
# Carrier phrases and fillers around a name, longest first (mr / hi / en and romanised speech).
NAME_CARRIERS = [
    "माझे पूर्ण नाव", "माझं पूर्ण नाव", "माझे नाव", "माझं नाव", "पूर्ण नाव", "माझं पूर्ण", "माझे पूर्ण", "माझा", "माझं", "माझे",
    "पूर्ण", "नाव", "मी", "आहे", "आहेत", "तर", "बरं", "हो", "ना",
    "मेरा पूरा नाम", "मेरा नाम", "पूरा नाम", "मेरा पूरा", "पूरा", "मेरा", "नाम", "मैं", "हूँ", "हूं", "है", "जी", "अच्छा", "हाँ", "हां",
    "my full name is", "my full name", "my name is", "full name is", "full name", "name is", "my name", "i am", "i'm",
    "this is", "it is", "it's", "myself", "okay", "ok", "so", "well", "yes", "ji",
    "mazha purna naav", "maza purna naav", "mazha naav", "maza naav", "majha naav", "mazha nav", "maza nav", "mera pura naam",
    "mera naam", "naav", "naam", "aahe", "hai", "mi", "main",
    # spoken variants seen in real transcripts (romanised, and English said in Devanagari script)
    "mazha poorn naav", "maza poorn naav", "majha poorn naav", "mazha purn naav", "majha purna naav", "mazha poorna naav",
    "majha", "mazha", "maza", "maaza", "poorn", "poorna", "purn", "purna", "pura", "poora", "nav",
    "mera poora naam", "mera pura nam", "mera nam", "naam hai", "my good name is", "my good name", "good name",
    "माय फुल नेम इज", "माय नेम इज", "माय नेम", "नेम इज", "फुल नेम", "आय ॲम", "आय एम", "माझं नाव आहे", "माझे नाव आहे",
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
    if dont_know(text):
        return Extraction("skipped", meta={"dont_know": True})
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
    # a corrected / repeated name ("Harshal … Harshal Shivaji Shirke"): keep the last full version
    first = tokens[0].casefold()
    later = [i for i, tk in enumerate(tokens) if i > 0 and tk.casefold() == first]
    if later:  # keep the longer version: "Harshal … Harshal Shivaji Shirke" -> the last; "Sunita Patil … Sunita" -> the first
        k = later[-1]
        tokens = tokens[k:] if len(tokens) - k >= k else tokens[:k]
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


# month names as spoken / transcribed in en, hi, mr ("7 March 1983", "७ मार्च १९८३", "सात मार्च" needs digits from STT)
_MONTHS = [("january", "jan", "जनवरी", "जानेवारी"), ("february", "feb", "फरवरी", "फ़रवरी", "फेब्रुवारी"),
           ("march", "mar", "मार्च"), ("april", "apr", "अप्रैल", "एप्रिल"), ("may", "मई", "मे"), ("june", "jun", "जून"),
           ("july", "jul", "जुलाई", "जुलै"), ("august", "aug", "अगस्त", "ऑगस्ट"),
           ("september", "sep", "sept", "सितंबर", "सितम्बर", "सप्टेंबर"), ("october", "oct", "अक्टूबर", "ऑक्टोबर"),
           ("november", "nov", "नवंबर", "नवम्बर", "नोव्हेंबर"), ("december", "dec", "दिसंबर", "दिसम्बर", "डिसेंबर")]
_MONTH_NO = {name: i + 1 for i, names in enumerate(_MONTHS) for name in names}
_MONTH_RE = "|".join(sorted(map(re.escape, _MONTH_NO), key=len, reverse=True))


def _date(text: str) -> Extraction:
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", text)
    if m:
        return Extraction("ok", m.group(0), CONF_NUMBER)
    text = text.translate(str.maketrans("०१२३४५६७८९", "0123456789"))
    low = text.casefold()
    m = (re.search(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s*(?:of\s+)?({_MONTH_RE})(?![a-z])[\s,]*(\d{{4}})\b", low)
         or re.search(rf"\b({_MONTH_RE})(?![a-z])\s*(\d{{1,2}})(?:st|nd|rd|th)?[\s,]+(\d{{4}})\b", low))
    if m:
        a, b, y = m.groups()
        d, mo = (a, _MONTH_NO[b]) if a.isdigit() else (b, _MONTH_NO[a])
        try:
            return Extraction("ok", date(int(y), mo, int(d)).isoformat(), CONF_NUMBER)
        except ValueError:
            return Extraction("ok", f"{y}-{mo:02d}-{int(d):02d}", 0.6)  # let validation reject it
    m = re.search(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})", text)
    if m:
        d, mo, y = (int(x) for x in m.groups())
        try:
            return Extraction("ok", date(y, mo, d).isoformat(), CONF_NUMBER)
        except ValueError:
            return Extraction("ok", f"{y}-{mo:02d}-{d:02d}", 0.6)  # let validation reject it
    if has_any(text, {"today", "आज"}):
        return Extraction("ok", date.today().isoformat(), CONF_EXACT)
    return Extraction("none")


# ------------------------------------------------------------------ "don't know" and the clean / messy check
DONT_KNOW = [
    "माहीत नाही", "माहित नाही", "ठाऊक नाही", "आठवत नाही", "मला माहीत नाही", "माहिती नाही",
    "पता नहीं", "नहीं पता", "मालूम नहीं", "नहीं मालूम", "याद नहीं",
    "don't know", "dont know", "do not know", "no idea", "not sure", "don't remember", "can't remember",
    "mahit nahi", "maahit nahi", "mahiti nahi", "thauk nahi", "pata nahi", "nahi pata", "malum nahi", "maloom nahi",
]


def dont_know(text: str) -> bool:
    t = " " + re.sub(r"[।॥.,!?;:]+", " ", text.casefold().replace("’", "'")) + " "
    return any(f" {p} " in re.sub(r"\s+", " ", t) for p in DONT_KNOW)


# Words that do not belong inside a name or place: pronouns, verbs and fillers in mr / hi / en (Latin and Devanagari).
# If one is left after the rules, the answer still holds a sentence and the AI extractor is asked to clean it.
SENTENCE_WORDS = {normalize(w) for w in [
    "i", "we", "my", "our", "me", "us", "you", "your", "he", "she", "they", "it", "is", "am", "are", "was", "were", "be",
    "live", "lives", "living", "stay", "stays", "go", "goes", "going", "come", "comes", "have", "has", "had", "do",
    "does", "did", "will", "would", "can", "the", "a", "an", "and", "or", "but", "so", "to", "of", "that", "this",
    "there", "here", "what", "okay", "ok", "yes", "no", "listen", "please", "name", "village", "address",
    "toh", "to", "par", "pan", "aur", "bhi", "nahi", "nahin", "hai", "hain", "tha", "thi", "kar", "karke", "karna",
    "padega", "diya", "diye", "usne", "waise", "achha", "accha", "thoda", "kaam", "ki", "ka", "ke", "ko", "se",
    "mein", "me", "ahe", "aahe", "aahet", "ani", "mhanun", "tar", "bara", "haan", "ha", "ho", "ji",
    "मी", "आम्ही", "माझा", "माझं", "माझे", "माझी", "आमचा", "आमचं", "आमचे", "तुम्ही", "आहे", "आहेत", "होतो", "होते",
    "राहतो", "राहते", "राहतात", "जातो", "जाते", "जातात", "आणि", "पण", "तर", "म्हणून", "काय", "हो", "नाही", "बरं",
    "मैं", "हम", "मेरा", "मेरी", "मेरे", "हमारा", "हमारी", "हमारे", "आप", "है", "हैं", "था", "थी", "रहते", "रहता",
    "रहती", "जाते", "जाता", "जाती", "और", "भी", "तो", "पर", "नहीं", "कर", "करके", "दिया", "हाँ", "हां", "जी", "अच्छा",
    "क्या", "का", "की", "के", "को", "से", "में",
]}
# Longest plausible answer, in words, per kind of field.
MAX_WORDS = {"person_name": 4, "place": 5, "facility": 5, "address": 14, "text": 14}


def needs_ai(field_id: str, ex: "Extraction", form: FormSpec | None = None) -> bool:
    """Free-text answers only: True when the rule result still looks like a sentence, not just the answer
    (leftover pronouns / verbs / fillers, too many words, or an implausible name). Structured answers never need it."""
    f = current_form(form)["by_id"].get(field_id) or {}
    if f.get("type") != "text" or ex.status != "ok" or not isinstance(ex.value, str):
        return False
    kind = kind_of(f)
    words = [w for w in re.split(r"[\s,]+", ex.value) if w]
    if len(words) > MAX_WORDS.get(kind, 14) or ex.meta.get("name_check") == "unsure":
        return True
    allowed = ADDRESS_WORDS if kind in ("address", "text") else set()
    return any(normalize(w) in SENTENCE_WORDS - allowed for w in words)


# Normal inside an address ("near the temple", "Shivapur village"), so not a sign of a sentence there.
ADDRESS_WORDS = {normalize(w) for w in ["the", "a", "an", "and", "of", "to", "village", "near", "behind", "opposite",
                                        "road", "ke", "ki", "ka", "के", "की", "का", "जवळ", "पास"]}


def verify_span(value: str, transcript: str) -> str | None:
    """The AI must copy the answer from the transcript. Returns the matching words as they appear in the
    transcript (punctuation and case ignored), or None if the value is not there, so an invented answer is refused."""
    norm = lambda t: [w for w in re.split(r"[\s.,!?;:।॥\"'()\-]+", t.casefold()) if w]  # noqa: E731
    want, have = norm(value or ""), norm(transcript)
    orig = [w for w in re.split(r"[\s.,!?;:।॥\"'()\-]+", transcript) if w]
    if not want or len(orig) != len(have):
        return None
    def same(h: str, w: str) -> int:  # 0 = no; else how many letters of the transcript word to keep
        if h == w:
            return len(h)
        # Marathi / Hindi case endings stuck to the word: "शिवापूरला" holds the answer "शिवापूर"
        return len(w) if h.startswith(w) and h[len(w):] in CASE_ENDINGS else 0

    for i in range(len(have) - len(want) + 1):
        keep = [same(have[i + j], w) for j, w in enumerate(want)]
        if all(keep):
            return " ".join(o[:k] for o, k in zip(orig[i:i + len(want)], keep))
    return None


CASE_ENDINGS = {"ला", "ले", "त", "ात", "मध्ये", "मधे", "मधून", "हून", "ून", "चा", "ची", "चे", "च्या", "ने", "ना", "ही", "च",
                "कडे", "पर्यंत", "जवळ", "वर", "ाला", "ात", "la", "madhe", "madhye", "cha", "chi", "che", "chya", "hun",
                "kade", "ne", "na", "mein", "me", "se"}


def tidy(field_id: str, value: str, form: FormSpec | None = None) -> str:
    """Same presentation as the rules: names in title case, other text with a capital first letter."""
    if kind_of(current_form(form)["by_id"].get(field_id, {})) == "person_name":
        return " ".join(t[:1].upper() + t[1:] for t in value.split())
    return value[:1].upper() + value[1:]


def extract(field_id: str, text: str, form: FormSpec | None = None) -> Extraction:
    f = current_form(form)["by_id"][field_id]
    t = f["type"]
    if t in ("choice", "yesno") and dont_know(text) and not _says_dont_know(f):
        return Extraction("skipped", meta={"dont_know": True})  # "माहीत नाही" is not "नाही"
    if t == "yesno" and {o["value"] for o in f.get("options", [])} == {"Y", "N"}:
        return _yesno(f, text)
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
    if t == "pincode":
        digits = parse_digit_string(text)
        return Extraction("ok", digits, CONF_NUMBER) if len(digits) == 6 else Extraction("none")
    if t == "email":
        return _email(text)
    if t == "identifier":
        return _identifier(text)
    if t in ("abha_number", "lgd_code"):
        digits = parse_digit_string(text)
        ok = len(digits) == 14 if t == "abha_number" else 1 <= len(digits) <= 8
        return Extraction("ok", digits, CONF_NUMBER) if ok else Extraction("none")
    if t == "abha_address":
        m = re.search(r"[a-z0-9][a-z0-9._]{2,31}@(abdm|sbx)\b", _spoken_at(text))  # "kavita dot p at the rate abdm"
        return Extraction("ok", m.group(0), CONF_TEXT) if m else Extraction("none")
    if t == "hfr_id":
        m = re.search(r"IN\d{8,12}", re.sub(r"[\s-]", "", text.upper()).replace("आयएन", "IN"))
        return Extraction("ok", m.group(0), CONF_NUMBER) if m else Extraction("none")
    if t == "date":
        return _date(text)
    if t == "text":
        return _name(f, text) if kind_of(f) == "person_name" else _text(f, text)
    return Extraction("none")


# Spoken email ("kavita dot pawar at the rate gmail dot com", "@" in Devanagari speech) -> kavita.pawar@gmail.com
_EMAIL_SAYS = [(r"\b(at the rate( of)?|at sign|at the|at)\b|ॲट द रेट|एट द रेट|ॲट|एट", "@"), (r"\b(dot|period)\b|डॉट", "."),
               (r"\bunderscore\b|अंडरस्कोर", "_"), (r"\b(dash|hyphen)\b|डॅश|डैश", "-")]


def _spoken_at(text: str) -> str:
    t = text.lower()
    for pat, rep in _EMAIL_SAYS:
        t = re.sub(pat, rep, t)
    # drop whitespace around @ . _ - ; each whitespace run is scanned once (no backtracking blow-up)
    return re.sub(r"(?<!\s)\s+(?=[@._-])|(?<=[@._-])\s+", "", t)


# words that end the spoken name before "@": "my email id is | priya shah 111 at gmail dot com"
_EMAIL_LEAD = {"is", "email", "e-mail", "mail", "id", "address", "my", "its", "it's", "was", "to", "send", "write",
               "and", "or", "also", "here", "this", "that"}

_EMAIL_LETTERS = frozenset("abcdefghijklmnopqrstuvwxyz")
_EMAIL_DOMAIN_CHARS = _EMAIL_LETTERS | frozenset("0123456789.-")
_EMAIL_LOCAL_CHARS = _EMAIL_DOMAIN_CHARS | frozenset("_%+")


def _find_email(t: str) -> str | None:
    """Linear-time equivalent of re.search(r"[a-z0-9._%+-]+@[a-z0-9.-]+\\.[a-z]{2,}", t).group(0)."""
    at = t.find("@")
    while at != -1:
        start = at
        while start > 0 and t[start - 1] in _EMAIL_LOCAL_CHARS:
            start -= 1
        if start < at:
            end = at + 1
            while end < len(t) and t[end] in _EMAIL_DOMAIN_CHARS:
                end += 1
            d = t[at + 1:end]
            # greedy domain: the last ".xx" (two letters) preceded by at least one domain char
            for j in range(len(d) - 3, 0, -1):
                if d[j] == "." and d[j + 1] in _EMAIL_LETTERS and d[j + 2] in _EMAIL_LETTERS:
                    k = j + 3
                    while k < len(d) and d[k] in _EMAIL_LETTERS:
                        k += 1
                    return t[start:at + 1 + k]
        at = t.find("@", at + 1)
    return None


def _email(text: str) -> Extraction:
    t = text.lower()
    for pat, rep in _EMAIL_SAYS:
        t = re.sub(pat, rep, t)
    t = re.sub(r"(?<!\s)\s+(?=[@._-])|(?<=[@._-])\s+", "", t)
    at = t.find("@")
    if at > 0:  # speech splits a name into words ("shirke harshal 111"): join the words said right before "@"
        before = t[:at].split()
        n = len(before)
        while n and len(before) - n < 5 and before[n - 1] not in _EMAIL_LEAD and re.fullmatch(r"[a-z0-9._%+-]+", before[n - 1]):
            n -= 1
        if n < len(before):
            t = " ".join(before[:n] + ["".join(before[n:])]) + t[at:]
    email = _find_email(t)
    if email is None:
        return Extraction("none")
    # "gmail dot com" heard as "gmail dot co": Gmail has no .co address (yahoo.co.in etc. stay as said)
    return Extraction("ok", re.sub(r"@gmail\.(co|cm|con|om)$", "@gmail.com", email), CONF_TEXT)
