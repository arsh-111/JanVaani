"""Plan and resolve the independently evidenced answers in one family turn."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import Any, Literal

from . import dialogue, extraction, scoring
from .forms import DONE_STATUSES, LANGS, FormSpec, applies, current_form, form_scope, load_form, spoken
from .textnorm import INCH_WORDS, NUMBER_WORDS, normalize as normalize_text, parse_numbers
from .validation import ValidationIssue, apply_field_effects, validate_field

Answers = dict[str, Any]
FieldMeta = dict[str, dict[str, Any]]
MAX_FIELDS = 5
PROTECTED = DONE_STATUSES | {"needs_review", "manual_pending", "skipped_by_worker"}


@dataclass(frozen=True)
class Clause:
    text: str
    start: int
    end: int


@dataclass(frozen=True)
class BurstSpan:
    field_id: str
    text: str


@dataclass(frozen=True)
class FieldAttempt:
    clause: Clause
    rule: extraction.Extraction
    value_text: str = ""  # Scope of permissible provider evidence.


@dataclass(frozen=True)
class BurstPlan:
    text: str
    pointer: str | None
    attempts: dict[str, tuple[FieldAttempt, ...]]
    unresolved: tuple[str, ...]


@dataclass(frozen=True)
class BurstAnswer:
    field_id: str
    value: Any
    clause: Clause
    confidence: float
    method: str


@dataclass(frozen=True)
class PointerOutcome:
    kind: Literal["untouched", "accepted", "reask", "clarify", "skipped", "low_confidence"] = "untouched"
    issue: ValidationIssue | None = None
    candidates: tuple[Any, ...] = ()
    clause: Clause | None = None
    invalid_value: Any = None


@dataclass(frozen=True)
class BurstResult:
    accepted: tuple[BurstAnswer, ...]
    derived_answers: Answers
    cleared_fields: tuple[str, ...]
    pointer_outcome: PointerOutcome
    score: dict[str, Any]


def normalize(text: str) -> str:
    return normalize_text(text.replace("’", "'"))


def _phrases(text: str) -> frozenset[str]:
    return frozenset(normalize(part) for part in text.split("|"))


def _has(norm: str, phrases: frozenset[str]) -> bool:
    padded = f" {norm} "
    return any(f" {phrase} " in padded for phrase in phrases)


def _starts(norm: str, phrases: frozenset[str]) -> bool:
    return any(f"{norm} ".startswith(f"{phrase} ") for phrase in phrases)


NAME_WORDS = _phrases("name|नाव|नाम|नेम|naav|nav|naam|nam")
NAME_CUES = frozenset(
    normalize(cue) for cue in extraction.NAME_CARRIERS
    if len(normalize(cue).split()) > 1 and set(normalize(cue).split()) & NAME_WORDS
)
ADDRESS_CUES = _phrases(
    "i live in|we live in|i stay in|we stay in|i am from|we are from|i'm from|my address is|our address is|"
    "address is|my address|आमचा पत्ता|माझा पत्ता|मेरा पता|हमारा पता|पता है|मध्ये राहतो|"
    "आम्ही राहतो|मी राहतो|मी राहते|हम रहते हैं|मैं रहता हूँ|मैं रहती हूँ|mera pata|maza patta"
) & frozenset(map(normalize, extraction.PLACE_CARRIERS))
ADDRESS_LABELS = _phrases("address|पत्ता|पता")
PROFILE_CUES = {
    "asha_name": _phrases("asha worker's name|asha name|आशा कार्यकर्तीचे नाव|आशा कार्यकर्ता का नाम"),
    "mpw_anm_name": _phrases("mpw name|anm name|एएनएमचे नाव|एएनएम का नाम"),
    "village": _phrases("village is|my village|our village|माझं गाव|आमचं गाव|मेरा गांव|हमारा गांव"),
    "sub_centre": _phrases("sub centre|sub center|उपकेंद्र|उप केंद्र"),
    "phc": _phrases("phc|primary health centre|primary health center|प्राथमिक आरोग्य केंद्र|प्राथमिक स्वास्थ्य केंद्र"),
    "date": _phrases("date|दिनांक|तारीख"),
}
AGE_CUES = _phrases("age|my age|वय|माझं वय|माझे वय|उम्र|मेरी उम्र|vay|umar|umr")
AGE_UNITS = _phrases("year old|years old|year|years|वर्ष|वर्षे|वर्षांचा|वर्षांची|वर्षाचे|साल|बरस")
SELF = _phrases("i am|i'm|i have|my age|my name|my address|मी|मला|माझं|माझे|माझा|माझी|मैं|मुझे|मेरा|मेरी")
AGE_SUBJECT = _phrases("i am|i'm|मी|मैं")
ALTERNATIVES = _phrases("or|किंवा|या फिर|अथवा|किंवा मग")
PHONE = _phrases("phone|mobile|telephone|फोन|फोन नंबर|मोबाइल|मोबाईल|दूरध्वनी")
IDENTIFIER = _phrases("aadhaar|aadhar|वोटर आईडी|आधार|voter id|voter card|uid|id number|मतदार|ओळखपत्र|पहचान पत्र")
INSURANCE = _phrases("health insurance|insurance|विमा|बीमा|आयुष्मान|ayushman|pmjay")
WAIST = _phrases("waist|waist circumference|कंबर|कंबरेचा|कंबरेचे|कमर|कमर का घेरा|kambar|kamar")
LENGTH = _phrases("cm|centimetre|centimetres|centimeter|centimeters|सेमी|सेंटीमीटर") | frozenset(map(normalize, INCH_WORDS))
HEIGHT = _phrases("height|tall|उंची|लंबाई|कद|लम्बाई")
TOBACCO = _phrases(
    "tobacco|smoke|smoking|cigarette|cigarettes|bidi|beedi|gutka|khaini|धूम्रपान|तंबाखू|तंबाकू|"
    "विडी|बिडी|बीड़ी|बीड़ीं|सिगारेट|सिगरेट|गुटखा|खैनी|मावा"
)
ALCOHOL = _phrases("alcohol|liquor|beer|wine|दारू|शराब|daru|daaru|sharab")
DAILY = _phrases("daily|every day|everyday|रोज|दररोज|रोजच|रोजाना|हर दिन|roj")
OCCASIONAL = _phrases("sometimes|occasionally|rarely|कधीकधी|कधी कधी|कभी कभी|कभी कभार")
ACTIVITY = _phrases("exercise|exercising|walk|walking|physical activity|व्यायाम|कसरत|चालणे|चालतो|चालते|चलता|चलती|पैदल")
FAMILY = _phrases(
    "family|parents|mother|father|brother|sister|siblings|कुटुंबात|कुटुंब|घरात|वडील|वडिलांना|"
    "आई|आईला|आईवडील|भाऊ|भावाला|बहीण|बहिणीला|परिवार|घर में|माता|माँ|पिता|भाई|बहन|मम्मी|पापा"
)
OTHER_PERSON = FAMILY | _phrases(
    "he is|she is|he has|she has|he does|she does|his|her|their|you|your|wife|husband|son|daughter|child|"
    "त्याचं|त्याचे|त्याला|तिचं|तिचे|तिला|मुलगा|मुलगी|मुलाला|मुलीला|नवरा|बायको|"
    "उसका|उसकी|उसको|उसे|बेटा|बेटी|पति|पत्नी|तुमचा|तुमचं|तुम्हाला|आपका|आपकी|आपको"
)
CONDITIONS = _phrases(
    "bp|high blood pressure|diabetes|sugar|heart disease|बीपी|रक्तदाब|मधुमेह|शुगर|डायबिटीज|हृदयरोग|हृदयविकार|दिल की बीमारी"
)
COOKING = _phrases("cook|cooking|fuel|स्वयंपाक|इंधन|चूल|चूल्हा|खाना पकाने|ईंधन")
COOKING_FUEL = _phrases("firewood|lpg|kerosene|crop residue|cow dung cake|सरपण|एलपीजी|रॉकेल|गोवऱ्या|उपले|केरोसिन")
WORK = _phrases("work|at work|occupation|occupational|काम|कामावर|कारखान्यात|कामाच्या|काम पर|कार्यस्थल")
EXPOSURE = _phrases("exposed|exposure|smoke|gas|dust|धूर|धूळ|धुआं|धूल|संपर्क")
NEGATIVE = _phrases(
    "no|not|never|none|don't|doesn't|didn't|cannot|can't|नाही|नाय|नको|नहीं|नही|nahi|nahin|nope|"
    + "|".join(extraction.NEGATION)
)
AFFIRMATIVE = _phrases("yes|yeah|yep|हो|होय|हाँ|हां|haan|have|has|आहे|आहेत|होता|है|हैं|आला|होतो|येते|येतो")
EXPLICIT_YES = _phrases("yes|yeah|yep|हो|होय|हाँ|हां|haan")
TB = _phrases("tb|tuberculosis|टीबी|क्षयरोग")
CURRENT = _phrases("currently|now|सध्या|आत्ता|अभी|वर्तमान")
PAST = _phrases("had|past|before|previously|history|पूर्वी|आधी|पहले")
DURATION = {
    "day": _phrases("day|days|दिवस|दिन"),
    "week": _phrases("week|weeks|आठवडा|आठवडे|आठवड्यांपासून|आठवड्यांपेक्षा|हफ्ते|हफ़्ते|सप्ताह"),
    "month": _phrases("month|months|महिना|महिने|महिन्यांपासून|महीना|महीने"),
    "year": AGE_UNITS,
}

# Each phrase group must be present in the same assertion to identify the form item.
SYMPTOMS = {
    "b1_breathless": ("breathless|breathlessness|shortness of breath|difficulty breathing|trouble breathing|दम|धाप|सांस फूलना|सांस लेने में तकलीफ",),
    "b1_cough_2wk": ("cough|coughing|खोकला|खोकल्याचा|खांसी|खाँसी|khokla|khansi",),
    "b1_blood_sputum": ("blood|रक्त|खून", "sputum|phlegm|थुंकी|थुंकीत|बलगम"),
    "b1_fever_2wk": ("fever|ताप|बुखार",),
    "b1_weight_loss": ("weight loss|lost weight|losing weight|वजन कमी|वजन घट|वज़न घट",),
    "b1_night_sweats": ("night|रात्री|रात", "sweat|sweats|sweating|घाम|पसीना"),
    "b1_fits": ("fits|seizure|seizures|फिट|झटके|दौरे|मिर्गी",),
    "b1_mouth_opening": ("mouth|तोंड|मुंह|मुँह", "open|opening|उघडण्यास|उघडताना|खोलने", "trouble|difficulty|cannot|can't|अडचण|दिक्कत|तकलीफ"),
    "b1_mouth_ulcer": ("mouth|तोंडात|तोंड|मुंह|मुँह", "ulcer|sore|patch|growth|व्रण|जखम|गाठ|छाला"),
    "b1_voice_change": ("voice|आवाज|आवाजात|आवाज़", "change|changed|बदल|बदलला|बदलाव"),
    "b1_skin_patch": ("skin|त्वचा|त्वचेवर|त्वचेचा", "patch|discoloration|चट्टा|डाग|धब्बा"),
    "b1_grip_difficulty": ("grip|gripping|पकड|पकडताना|धरण्यास", "difficulty|trouble|cannot|can't|अडचण|दिक्कत|तकलीफ"),
    "b1_sensation_loss": ("palms|palm|soles|sole|तळहात|तळपाय|हथेली|तलवे", "numb|numbness|lost feeling|loss of sensation|बधिर|सुन्न|संवेदना"),
    "b2_breast_lump": ("breast|स्तन|स्तनात", "lump|गाठ|गांठ"),
    "b2_nipple_discharge": ("nipple|स्तनाग्र|निप्पल", "discharge|स्राव"),
    "b2_breast_shape": ("breast|स्तन|स्तनाच्या", "shape|size|आकार", "change|changed|बदल|बदलाव"),
    "b2_bleeding_between": ("bleeding|रक्तस्राव|रक्तस्त्राव|खून", "between periods|between my periods|पाळीच्या मध्ये|दो पाळ्यांच्या मध्ये|माहवारी के बीच"),
    "b2_bleeding_menopause": ("bleeding|रक्तस्राव|रक्तस्त्राव|खून", "after menopause|रजोनिवृत्तीनंतर|पाळी बंद झाल्यानंतर|रजोनिवृत्ति के बाद"),
    "b2_bleeding_intercourse": ("bleeding|रक्तस्राव|रक्तस्त्राव|खून", "after intercourse|after sex|संभोगानंतर|संबंध के बाद"),
    "b2_foul_discharge": ("vaginal|योनी|योनि", "discharge|स्राव", "foul|smelly|दुर्गंधी|दुर्गंध|बदबू"),
}
SYMPTOM_CUES = {fid: tuple(map(_phrases, groups)) for fid, groups in SYMPTOMS.items()}

WORD = re.compile(r"[\w\u0900-\u0963\u0970-\u097f]+")
WORD_CHARS = r"\w\u0900-\u0963\u0970-\u097f"
SEPARATOR = re.compile(
    rf"[,;!?।॥！？]+|\.(?![{WORD_CHARS}])|\n+|"  # "3.5", "x@gmail.com", "site.org/apply" stay whole
    rf"(?<![{WORD_CHARS}])(?:and|but|आणि|पण|और|लेकिन|मगर|ani|aur)(?![{WORD_CHARS}])", re.I
)
ADJACENT_CARRIERS = NAME_CUES | ADDRESS_CUES | AGE_CUES | AGE_SUBJECT | PHONE | IDENTIFIER | WAIST
MAX_CARRIER_WORDS = max(len(phrase.split()) for phrase in ADJACENT_CARRIERS)


def _choice_phrases(field: dict[str, Any]) -> frozenset[str]:
    return frozenset(
        normalize(phrase.lstrip("*"))
        for option in field.get("options", []) for lang in LANGS
        for phrase in [option["label"].get(lang, ""), *option.get("synonyms", {}).get(lang, [])]
        if phrase
    )


def _sex_cues(form: dict[str, Any]) -> frozenset[str]:
    return _choice_phrases(form.get("sex", {})) - _phrases(
        "f|m|other|इतर|अन्य|दूसरा|माणूस|आदमी"
    )


def _number_only(norm: str) -> bool:
    words = norm.split()
    return (bool(words) and all(word.isdecimal() or word in NUMBER_WORDS or word in ALTERNATIVES | {"and", "or"} for word in words)
            and bool(parse_numbers(norm)))


def _age_claim(norm: str) -> bool:
    if _has(norm, AGE_CUES):
        return True
    if not _has(norm, AGE_UNITS) or _has(norm, _phrases("ago|पूर्वी|पहले|पासून|से")):
        return False
    for unit in AGE_UNITS:
        before, separator, _ = f" {norm} ".partition(f" {unit} ")
        if not separator:
            continue
        before = before.strip()
        if _number_only(before) or any(before.startswith(f"{subject} ") and _number_only(before[len(subject):]) for subject in AGE_SUBJECT):
            return True
        _, verb, age = before.partition(" is ")
        if verb and _has(before, OTHER_PERSON) and _number_only(age):
            return True
    return False


def _waist_claim(norm: str) -> bool:
    if _has(norm, HEIGHT):
        return False
    unit_value = " ".join(word for word in norm.split() if word not in LENGTH)
    return _has(norm, WAIST) or (_has(norm, LENGTH) and (
        _number_only(unit_value) or _starts(norm, _phrases("measurement|माप|मोजून|नाप"))
    ))


def _sex_claim(norm: str, field: dict[str, Any], sex_cues: frozenset[str]) -> bool:
    if norm in sex_cues or (_starts(norm, SELF) and _has(norm, sex_cues)):
        return True
    if _starts(norm, _phrases("sex|gender|लिंग")):
        return _has(norm, _choice_phrases(field))
    if _starts(norm, sex_cues) and _has(norm, _phrases("आहे|है|हूँ")):
        return True
    words = set(norm.split()) - _phrases("and|or|आणि|और|किंवा|या")
    return bool(words) and words <= sex_cues


def _another_person(norm: str) -> bool:
    return _has(norm, OTHER_PERSON) and not _starts(norm, ADDRESS_CUES)


def _topics(norm: str, form: dict[str, Any], sex_cues: frozenset[str]) -> set[str]:
    checks = {
        "name": _has(norm, NAME_CUES) and not _has(norm, _phrases("company name|village name|place name|school name")),
        "age": _age_claim(norm),
        "sex": _sex_claim(norm, form.get("sex", {}), sex_cues),
        "telephone": _has(norm, PHONE),
        "identifier": _has(norm, IDENTIFIER),
        "health_insurance_scheme": _has(norm, INSURANCE),
        "address": _has(norm, ADDRESS_CUES) or _starts(norm, ADDRESS_LABELS),
        "a2_tobacco": _has(norm, TOBACCO) and not (_has(norm, WORK) and not _has(norm, _phrases("i smoke|tobacco|तंबाखू|तंबाकू"))),
        "a3_alcohol": _has(norm, ALCOHOL),
        "a4_waist": _waist_claim(norm),
        "a5_activity": _has(norm, ACTIVITY),
        "a6_family_history": _has(norm, CONDITIONS) and _has(norm, FAMILY),
        "c_cooking_fuel": _has(norm, COOKING) or _has(norm, COOKING_FUEL),
        "c_occupational": _has(norm, WORK) and _has(norm, EXPOSURE),
        "b1_family_tb": _has(norm, TB) and _has(norm, FAMILY) and not _has(norm, PAST),
        "b1_tb_history": _has(norm, TB) and _has(norm, PAST) and not _has(norm, FAMILY),
        "b1_anti_tb_drugs": _has(norm, TB) and _has(norm, _phrases("medicine|medicines|drugs|tablets|treatment|औषध|औषधे|गोळ्या|दवा|इलाज")),
    }
    topics = {fid for fid, present in checks.items() if present}
    topics.update(fid for fid, groups in SYMPTOM_CUES.items() if all(_has(norm, group) for group in groups))
    profiles = {fid for fid, cues in PROFILE_CUES.items() if _has(norm, cues)}
    if profiles & {"asha_name", "mpw_anm_name"}:
        topics.discard("name")
    topics.update(profiles)
    return topics


def _bare_reply(norm: str) -> bool:
    return norm in (NEGATIVE | EXPLICIT_YES | AFFIRMATIVE) or extraction.dont_know(norm) or _number_only(norm)


def _clause(text: str, start: int, end: int) -> Clause:
    raw = text[start:end]
    return Clause(raw.strip(), start + len(raw) - len(raw.lstrip()), end - len(raw) + len(raw.rstrip()))


def _carrier_hits(text: str, phrases: frozenset[str]) -> list[tuple[int, int]]:
    """Find whole carrier phrases in raw text, preferring the longest at each position."""
    words = list(WORD.finditer(text))
    normalized = [normalize(word.group()) for word in words]
    matches = []
    next_word = 0
    for i, word in enumerate(words):
        if i < next_word:
            continue
        for end in range(min(len(words), i + MAX_CARRIER_WORDS), i, -1):
            if " ".join(normalized[i:end]) in phrases and not SEPARATOR.search(text[word.start():words[end - 1].end()]):
                matches.append((word.start(), words[end - 1].end()))
                next_word = end
                break
    return matches


def split_clauses(text: str, form: FormSpec | None = None) -> list[Clause]:
    """Return raw spans, keeping delimiters inside a field's answer when it continues across them."""
    form_def = current_form(form)
    with form_scope(form_def):  # the rule helpers below read the form of this call
        return _split_clauses(text)


def _split_clauses(text: str) -> list[Clause]:
    form = load_form()["by_id"]
    sex_cues = _sex_cues(form)
    boundaries = [(match.start(), match.end()) for match in SEPARATOR.finditer(text)]
    boundaries.extend((start, start) for start, _ in _carrier_hits(text, ADJACENT_CARRIERS))
    parts: list[Clause] = []
    start = 0
    for left, right in sorted(boundaries) + [(len(text), len(text))]:
        if left < start:
            continue
        part = _clause(text, start, left)
        if part.text:
            parts.append(part)
        start = right

    clauses: list[Clause] = []
    for part in parts:
        if not clauses:
            clauses.append(part)
            continue
        previous = clauses[-1]
        before, after = normalize(previous.text), normalize(part.text)
        left_topics, right_topics = _topics(before, form, sex_cues), _topics(after, form, sex_cues)
        # Whitespace alone identifies an adjacent carrier, not a bare yes/no answer.
        delimiter = bool(SEPARATOR.search(text[previous.end:part.start]))
        bare_boundary = delimiter and (
            (right_topics and _bare_reply(before)) or (left_topics and _bare_reply(after)
             and (after in NEGATIVE | EXPLICIT_YES or not left_topics & {"age", "address", "telephone", "identifier", "a4_waist"}))
        )
        new_topic = right_topics and right_topics.isdisjoint(left_topics) and (
            left_topics or (delimiter and (right_topics.isdisjoint({"name", "address"})
                                           or _starts(before, SELF | OTHER_PERSON)))
        )
        unrelated_assertion = delimiter and left_topics and not right_topics and (
            _starts(after, SELF | OTHER_PERSON) or _has(after, HEIGHT)
            or (_starts(after, _phrases("my|our|माझ्या|मेरे|मेरी")) and _another_person(after))
        )
        if new_topic or bare_boundary or unrelated_assertion:
            clauses.append(part)
        else:
            clauses[-1] = _clause(text, previous.start, part.end)
    return clauses


def _open(fid: str, field: dict[str, Any], pointer: str | None, answers: Answers, meta: FieldMeta) -> bool:
    return (spoken(field) and (field["section"] != "general" or fid == pointer)
            and meta.get(fid, {}).get("status") not in PROTECTED and answers.get(fid) in (None, "", []))


def _bare_pointer(norm: str, field: dict[str, Any], text: str) -> extraction.Extraction:
    if not (_bare_reply(norm) or norm in _choice_phrases(field)):
        return extraction.Extraction("none")
    return _volunteered_rule(field["id"], text, norm) if field["id"] == "age" else extraction.extract(field["id"], text)


def _value_position(fid: str, text: str) -> str:
    hits = _carrier_hits(text, NAME_CUES if fid == "name" else ADDRESS_CUES | ADDRESS_LABELS)
    if hits:
        return text[hits[0][1]:].strip(" ,:;.-")
    return ""


def _polarity(norm: str) -> str | None:
    if _has(norm, NEGATIVE):
        return "N"
    if _has(norm, AFFIRMATIVE | _phrases("suffer from|suffering from|family history of|taking|experiencing|noticed|feel|feeling|get")):
        return "Y"
    return None


def _family_polarity(norm: str, polarity: str | None) -> str | None:
    if polarity != "Y" or _has(norm, _phrases("family history of|there is")):
        return polarity
    # “I have a brother” does not assert what the brother has.
    for relative in FAMILY:
        _, matched, rest = f" {norm} ".partition(f" {relative} ")
        if matched and _has(rest, AFFIRMATIVE | _phrases("suffers from|diagnosed with|suffering from")):
            return polarity
    return None


def _yes_no(fid: str, polarity: str | None) -> extraction.Extraction:
    if polarity is None:
        return extraction.Extraction("none")
    return extraction.extract(fid, "yes" if polarity == "Y" else "no")


def _duration(norm: str) -> tuple[float, str] | None:
    nums = parse_numbers(norm)
    units = [unit for unit, cues in DURATION.items() if _has(norm, cues)]
    if len(nums) == 1 and len(units) == 1:
        return nums[0], units[0]
    return None


VALUE_CARRIERS = {"name": NAME_CUES, "address": ADDRESS_CUES | ADDRESS_LABELS,
                  "telephone": PHONE, "identifier": IDENTIFIER}


def _conflicting_values(fid: str, text: str, norm: str) -> extraction.Extraction | None:
    if fid not in VALUE_CARRIERS:
        return None
    hits = _carrier_hits(text, VALUE_CARRIERS[fid])
    values = []
    for i, (start, end) in enumerate(hits):
        stop = hits[i + 1][0] if i + 1 < len(hits) else len(text)
        if not normalize(text[end:stop]):
            continue
        rule = extraction.extract(fid, text[start:stop])
        if rule.status == "ok" and rule.value not in values:
            values.append(rule.value)
    if fid in {"name", "address"} and _has(norm, ALTERNATIVES):
        variants = re.split(r"(?<!\s)\s++(?:or|किंवा(?: मग)?|या फिर|अथवा)\s+", text, flags=re.I)
        values = [rule.value for variant in variants if (rule := extraction.extract(fid, variant)).status == "ok"]
        return extraction.Extraction("ambiguous", candidates=values)
    if len(values) > 1:
        return extraction.Extraction("ambiguous", candidates=values)
    if len(hits) > 1 and len(values) == 1 and fid in {"telephone", "identifier"}:
        return extraction.Extraction("ok", values[0], extraction.CONF_NUMBER)
    return None


def _volunteered_rule(fid: str, text: str, norm: str) -> extraction.Extraction:
    """Run the single-field rules only inside an owned assertion, with its required qualifiers."""
    if extraction.dont_know(text):
        rule = extraction.extract(fid, text)
        return rule if rule.status == "skipped" else extraction.Extraction("none")
    conflict = _conflicting_values(fid, text, norm)
    if conflict is not None:
        return conflict
    polarity = _polarity(norm)
    if fid == "a2_tobacco":
        rule = extraction.extract(fid, text)
        if polarity == "N" and rule.status == "ok" and rule.value == "daily":
            return extraction.Extraction("none")
        if rule.status == "none" and polarity == "N":
            return extraction.extract(fid, "no")
        return rule
    if fid == "a3_alcohol":
        if polarity == "N" and _has(norm, EXPLICIT_YES):
            return extraction.Extraction("ambiguous", candidates=["Y", "N"])
        if polarity == "N" or _has(norm, OCCASIONAL):
            return _yes_no(fid, "N")
        return _yes_no(fid, "Y" if _has(norm, DAILY) else None)
    if fid == "sex" and polarity == "N":
        return extraction.Extraction("none")
    if fid == "a5_activity":
        numbers = parse_numbers(text)
        minutes = _has(norm, _phrases("min|minute|minutes|मिनिट|मिनिटे|मिनट"))
        hours = _has(norm, _phrases("hour|hours|तास|घंटे|घंटा"))
        daily = _has(norm, DAILY | _phrases("per day|a day|each day"))
        weekly = _has(norm, DURATION["week"])
        if len(numbers) == 1 and (minutes or hours) and (daily or weekly) and polarity != "N":
            unit = "hours" if hours else "minutes"
            return extraction.extract(fid, f"{numbers[0]:g} {unit}" + (" daily" if daily else ""))
        if polarity == "N" and not numbers:
            return extraction.extract(fid, "no")
        return extraction.Extraction("none")
    if fid == "c_cooking_fuel":
        return extraction.extract(fid, text) if polarity != "N" else extraction.Extraction("none")
    if fid == "c_occupational":
        if polarity == "N":
            denies_exposure = _has(norm, _phrases("no exposure|not exposed|never exposed|संपर्क नाही|संपर्क नहीं"))
            return extraction.extract(fid, "no") if denies_exposure else extraction.Extraction("none")
        return extraction.extract(fid, text)
    if fid == "date" and not re.search(r"\d{4}-\d{2}-\d{2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{4}", text):
        return extraction.Extraction("none")
    if fid in {"b1_cough_2wk", "b1_fever_2wk", "b1_mouth_ulcer"}:
        duration = _duration(norm)
        if duration is None:
            return extraction.Extraction("none")
        amount, unit = duration
        days = amount * {"day": 1, "week": 7, "month": 30, "year": 365}[unit]
        longer = _has(norm, _phrases("over|more than|longer than|जास्त|अधिक|से ज्यादा|आठवड्यांपेक्षा"))
        if fid == "b1_mouth_ulcer":
            unhealed = _has(norm, _phrases("not healed|hasn't healed|still there|बरा झाला नाही|ठीक नहीं हुआ"))
            healed = _has(norm, _phrases("has healed|it healed|बरा झाला|ठीक हुआ")) and not unhealed
            if healed or (polarity == "N" and not unhealed) or days < 14:
                return _yes_no(fid, "N")
            return _yes_no(fid, "Y" if unhealed or polarity == "Y" else None)
        lower_bound = _has(norm, _phrases("at least|किमान|कम से कम"))
        shorter = not lower_bound and _has(norm, _phrases("under|less than|shorter than|कमी|से कम"))
        if (longer and days < 14) or (shorter and days > 14) or (lower_bound and days <= 14):
            return extraction.Extraction("none")
        return _yes_no(fid, "Y" if polarity != "N" and (days > 14 or days == 14 and longer) else "N")
    if fid == "b1_anti_tb_drugs" and not _has(norm, CURRENT | _phrases("taking|घेतो|घेते|ले रहा|ले रही")):
        return extraction.Extraction("none")
    if fid == "b1_weight_loss" and not _has(norm, CURRENT | _phrases("recently|अलीकडे|हल्ली|हाल में")):
        return extraction.Extraction("none")
    if fid == "b2_nipple_discharge" and polarity != "N" and not _has(norm, _phrases("blood|bloody|blood stained|रक्त|खून")):
        return extraction.Extraction("none")
    if fid == "address" and _starts(norm, ADDRESS_LABELS):
        return extraction.extract(fid, _value_position(fid, text))
    if fid in {"a6_family_history", "b1_family_tb"}:
        polarity = _family_polarity(norm, polarity)
    if fid in SYMPTOM_CUES or fid.startswith("b1_") or fid in {"a6_family_history", "health_insurance_scheme"}:
        if polarity == "N" and _has(norm, EXPLICIT_YES):
            return extraction.Extraction("ambiguous", candidates=["Y", "N"])
        if fid in {"b1_mouth_opening", "b1_grip_difficulty"} and _has(norm, _phrases("cannot|can't")):
            polarity = "Y"
        if fid in {"b1_tb_history", "b1_weight_loss", "b1_voice_change"} and polarity is None:
            polarity = "Y" if _has(norm, _phrases("had tb|lost weight|voice changed")) else None
        return _yes_no(fid, polarity)
    if fid == "age" and re.search(r"\d", norm) and _has(norm, ALTERNATIVES):
        # The legacy parser prefers digits; compare spoken alternatives explicitly inside a burst.
        alternatives = sorted(set(parse_numbers(text) + parse_numbers(re.sub(r"\d+", "", norm))))
        if len(alternatives) > 1:
            return extraction.Extraction("ambiguous", candidates=[int(n) for n in alternatives])
    return extraction.extract(fid, text)


def _value_for_rule(fid: str, attempt: FieldAttempt) -> extraction.Extraction:
    if extraction.needs_ai(fid, attempt.rule):
        return extraction.Extraction("none")
    return attempt.rule


def _combine(fid: str, attempts: tuple[FieldAttempt, ...]) -> tuple[FieldAttempt, extraction.Extraction]:
    choices: list[Any] = []
    accepted: list[tuple[FieldAttempt, extraction.Extraction]] = []
    for attempt in attempts:
        rule = _value_for_rule(fid, attempt)
        if rule.status in ("ok", "skipped"):
            accepted.append((attempt, rule))
        for value in ([rule.value] if rule.status == "ok" else rule.candidates):
            if value not in choices:
                choices.append(value)
    if any(attempt.rule.status == "ambiguous" for attempt in attempts) or len(choices) > 1:
        return attempts[0], extraction.Extraction("ambiguous", candidates=choices)
    if accepted:
        return next((pair for pair in accepted if pair[1].status == "ok"), accepted[0])
    return attempts[0], extraction.Extraction("none")


def _clause_rule(fid: str, clause: Clause, form: dict[str, Any], sex_cues: frozenset[str]) -> extraction.Extraction:
    if form[fid]["type"] == "yesno" or fid == "a2_tobacco":
        # A same-field continuation stays one clause, but separate claims may conflict.
        assertions = [piece for piece in SEPARATOR.split(clause.text) if fid in _topics(normalize(piece), form, sex_cues)]
        if len(assertions) > 1:
            attempts = tuple(FieldAttempt(clause, _volunteered_rule(fid, piece, normalize(piece))) for piece in assertions)
            return _combine(fid, attempts)[1]
    return _volunteered_rule(fid, clause.text, normalize(clause.text))


def plan_burst(text: str, *, pointer: str | None, answers: Answers, meta: FieldMeta,
               form: FormSpec | None = None) -> BurstPlan | None:
    """Several answers in one family turn: which fields it evidences (rules only). `form`: the record's form."""
    form_def = current_form(form)
    with form_scope(form_def):  # the rule helpers below read the form of this call
        return _plan_burst(text, pointer=pointer, answers=answers, meta=meta)


def _plan_burst(text: str, *, pointer: str | None, answers: Answers, meta: FieldMeta) -> BurstPlan | None:
    form = load_form()["by_id"]
    sex_cues = _sex_cues(form)
    assignments: dict[str, list[FieldAttempt]] = {}
    other_subject = False
    for clause in _split_clauses(text):
        norm = normalize(clause.text)
        topics = _topics(norm, form, sex_cues)
        mentions_other = _another_person(norm) and norm not in sex_cues and not (
            "sex" in topics and _starts(norm, SELF) and len(topics) == 1
        )
        suggestions = dict.fromkeys([fid for fid, _ in dialogue.topic_scores(clause.text)] + sorted(topics))
        for fid in suggestions:
            if (fid not in topics or fid not in form or not spoken(form[fid])
                    or (form[fid]["section"] == "general" and fid != pointer)):
                continue
            if (mentions_other and fid not in {"a6_family_history", "b1_family_tb"}
                or (other_subject and fid in {"age", "sex"} and (_bare_reply(norm) or norm in sex_cues))):
                continue
            rule = _clause_rule(fid, clause, form, sex_cues)
            value_text = _value_position(fid, clause.text) if fid in {"name", "address"} else ""
            assignments.setdefault(fid, []).append(FieldAttempt(clause, rule, value_text))
        if not topics and pointer in form and spoken(form[pointer]) and not mentions_other and not other_subject:
            rule = _bare_pointer(norm, form[pointer], clause.text)
            if rule.status != "none":
                assignments.setdefault(pointer, []).append(FieldAttempt(clause, rule))
        if mentions_other or topics or _starts(norm, SELF):
            other_subject = mentions_other and bool(topics & {"age", "name", "sex"} or _has(norm, sex_cues))

    if len(assignments) < 2:
        return None
    attempts = {fid: tuple(items) for fid, items in assignments.items()}
    unresolved = tuple(
        fid for fid, items in attempts.items()
        if _open(fid, form[fid], pointer, answers, meta) and len(items) == 1 and items[0].value_text
        and extraction.needs_ai(fid, items[0].rule)
    )
    return BurstPlan(text, pointer, attempts, unresolved)


def _provider_answers(plan: BurstPlan, spans: list[BurstSpan], allowed: set[str]) -> dict[str, extraction.Extraction]:
    counts = Counter(span.field_id for span in spans if isinstance(span, BurstSpan) and isinstance(span.field_id, str))
    verified_answers = {}
    for span in spans:
        if (not isinstance(span, BurstSpan) or not isinstance(span.field_id, str) or span.field_id not in allowed
                or counts[span.field_id] != 1 or not isinstance(span.text, str)):
            continue
        fid = span.field_id
        attempt = plan.attempts[fid][0]
        copied = extraction.verify_span(span.text, plan.text)
        scoped = extraction.verify_span(copied, attempt.value_text) if copied else None
        if scoped and extraction.verify_span(scoped, attempt.clause.text):
            value = extraction.tidy(fid, scoped)
            rule = extraction.extract(fid, value)
            if rule.status == "ok" and not extraction.needs_ai(fid, rule) and normalize(rule.value) == normalize(value):
                verified_answers[fid] = extraction.Extraction("ok", value, extraction.CONF_AI, method="ai")
    return verified_answers


def _needs_sex(fid: str, form: dict[str, Any]) -> bool:
    return (form[fid].get("applies_if") or {}).get("field") == "sex"


def _dependency_order(ids: Iterable[str], form: dict[str, Any]) -> list[str]:
    """Apply sex as soon as a waist measurement or B2 answer needs it."""
    order = list(ids)
    if "sex" in order:
        sex = order.index("sex")
        first_dependent = next((i for i, fid in enumerate(order) if fid == "a4_waist" or _needs_sex(fid, form)), sex)
        if first_dependent < sex:
            order.insert(first_dependent, order.pop(sex))
    return order


def _issue(fid: str, code: str, message: str) -> PointerOutcome:
    return PointerOutcome("reask", ValidationIssue(field_id=fid, code=code, message=message))


def resolve_burst(plan: BurstPlan, *, answers: Answers, meta: FieldMeta, confidence: float, spans: list[BurstSpan],
                  form: FormSpec | None = None) -> BurstResult:
    """Validate a plan's answers (and the AI's copied spans) against the live record. `form`: the record's form."""
    form_def = current_form(form)
    with form_scope(form_def):  # the rule helpers below read the form of this call
        return _resolve_burst(plan, answers=answers, meta=meta, confidence=confidence, spans=spans)


def _resolve_burst(plan: BurstPlan, *, answers: Answers, meta: FieldMeta,
                   confidence: float, spans: list[BurstSpan]) -> BurstResult:
    form = load_form()["by_id"]
    pointer = plan.pointer
    eligible = {fid: items for fid, items in plan.attempts.items()
                if fid in form and _open(fid, form[fid], pointer, answers, meta)}
    outcome = PointerOutcome()
    if confidence < extraction.CONF_REJECT:
        if pointer in eligible:
            outcome = PointerOutcome("low_confidence", ValidationIssue(
                field_id=pointer, code="invalid", message="Low recognition confidence",
            ), clause=eligible[pointer][0].clause)
        return BurstResult((), {}, (), outcome, scoring.compute(answers))

    provider = _provider_answers(plan, spans, set(plan.unresolved) & eligible.keys())
    staged = dict(answers)
    staged_meta = dict(meta)
    staged_cleared: tuple[str, ...] = ()
    valid: dict[str, BurstAnswer] = {}
    for fid in _dependency_order(eligible, form):
        attempt, rule = _combine(fid, eligible[fid])
        rule = provider.get(fid, rule)
        if not applies(form[fid], staged):
            decision = _issue(fid, "contradiction", "Field does not apply to the current record")
        elif rule.status == "ambiguous":
            decision = PointerOutcome("clarify", candidates=tuple(rule.candidates))
        elif rule.status == "skipped":
            decision = PointerOutcome("skipped")
        elif rule.status == "ok":
            value, issues = validate_field(fid, rule.value, staged)
            if issues:
                decision = PointerOutcome("reask", issues[0], invalid_value=rule.value)
            else:
                staged[fid] = value
                cleared = apply_field_effects(fid, staged, staged_meta)
                if cleared:
                    staged_cleared = cleared
                valid[fid] = BurstAnswer(fid, value, attempt.clause, min(confidence, rule.confidence), rule.method)
                decision = PointerOutcome("accepted")
        else:
            decision = _issue(fid, "invalid", f"No answer for '{form[fid]['label']['en']}' found in what was said")
        if fid == pointer:
            outcome = replace(decision, clause=attempt.clause)

    def required(fid: str) -> set[str]:
        return {fid, "sex"} if _needs_sex(fid, form) and "sex" in valid else {fid}

    selected = required(pointer) if pointer in valid else set()
    utterance_order = sorted(valid, key=lambda fid: valid[fid].clause.start)
    for fid in utterance_order:
        group = selected | required(fid)
        if len(group) <= MAX_FIELDS:
            selected = group

    accepted = tuple(valid[fid] for fid in _dependency_order((fid for fid in utterance_order if fid in selected), form))
    final = {**answers, **{answer.field_id: answer.value for answer in accepted}}
    derived = {"a1_age": staged["a1_age"]} if "age" in selected else {}
    final.update(derived)
    cleared = staged_cleared if "sex" in selected else ()
    for fid in cleared:
        final.pop(fid, None)
    return BurstResult(accepted, derived, cleared, outcome, scoring.compute(final))
