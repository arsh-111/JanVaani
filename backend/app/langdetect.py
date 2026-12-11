"""Lightweight per-utterance language detection for Marathi / Hindi / English (incl. code-mixing, romanised speech).

No model, no network: each token votes for a language if it is a *marker* for exactly one language. Markers come
from hand lists plus the form itself (words that appear in one language's prompts/synonyms but not the others).
Digits and words shared by Hindi and Marathi (रोज, चार, आठ ...) vote for nobody.
"""
from __future__ import annotations

from collections import Counter
from functools import lru_cache
from typing import Any

from .forms import LANGS, FormSpec, current_form, get_form
from .textnorm import _HI, _MR, normalize

MR_WORDS = """आहे आहेत नाही नाय होय हो होतो होते होती होता माझं माझे माझा माझी माझ्या तुम्ही तुमचे तुमचा तुमची तुमच्या
आम्ही आमचे आणि पण काय कधी कधीच कधीकधी नको खूप जास्त थोडं थोडे आता पूर्वी आधी येतो येते जातो जाते करतो करते
घेतो घेते खातो खाते पितो पिते पीत झाले झाला झाली वर्षांची वर्षांचा वर्षे वर्ष किती कोणी कोणाला त्यांना वडिलांना
आईला घरी इथे तिथे सांगा बोला ऐका हे ते ती तो मी मला आम्हाला नव्हते नव्हता अजिबात दररोज चालते चालतो""".split()
HI_WORDS = """है हैं था थी थे हूँ हूं हो नहीं नही हाँ हां जी मेरा मेरी मेरे आप आपका आपकी आपके क्या और लेकिन कभी
बहुत ज़्यादा ज्यादा थोड़ा अब पहले आता आती जाता जाती करता करती करते लेता लेती खाता खाती पीता पीती हुआ हुई साल
कितना कितनी किसी किसको उनको पिताजी माँ घर यहाँ वहाँ बताइए बोलिए सुनिए यह वह मैं मुझे हमें में से को का की के
बिल्कुल रोज़ाना हमेशा चलता चलती""".split()
EN_WORDS = """yes no yeah yep nope i i'm im am is are was were my me mine you your he she his her they them we our it
its this that the a an and or but not never sometimes always daily every day days week weeks year years old have has
had do does did don't dont doesn't any some none nothing much little more less very about around since ago cough fever
blood weight night sweat sweats pain breath breathing mouth voice skin hands fingers feet father mother brother sister
family wife husband son daughter work house village name address phone number centimetre centimetres cm inch inches
minutes hours walk walking smoke drink alcohol tobacco gas wood coal kerosene female male woman man other skip next
repeat okay ok sure correct right wrong please sorry thank thanks""".split()
# Romanised Hindi / Marathi (common in Latin-script STT output and typed input)
HI_ROMAN = "haan haa hai hain tha thi mera meri mere aap aapka kya aur nahin nahi nai bilkul roz rozana saal kabhi pehle".split()
MR_ROMAN = "ho hoy hoi aahe ahe aahet naahi nahi nako majha maza mazha majhe tumhi tumcha kadhi kadhich kahi roj varsh varsha".split()
AMBIGUOUS_ROMAN = {"nahi", "nai", "ho"}  # used by both Hindi and Marathi speakers
ROMAN = set(HI_ROMAN) | set(MR_ROMAN) | AMBIGUOUS_ROMAN | {"han", "nahin"}
HI_ROMAN += ["mujhe", "mujhko", "hum", "hamara", "khansi", "bukhar", "han"]
MR_ROMAN += ["mala", "amhi", "khokla", "taap", "aani"]


def lexicon(form: FormSpec | None = None) -> dict[str, str]:
    return _lexicon(current_form(form).key)


@lru_cache(maxsize=16)
def _lexicon(key: str) -> dict[str, str]:
    """token -> language, only for tokens that belong to exactly one language."""
    votes: dict[str, set[str]] = {}

    def add(tok: str, lang: str) -> None:
        if tok and not tok.isdigit() and len(tok) > 1:
            votes.setdefault(tok, set()).add(lang)

    for lang, words in (("mr", MR_WORDS), ("hi", HI_WORDS), ("en", EN_WORDS)):
        for w in words:
            add(normalize(w), lang)
    for w in HI_ROMAN:
        if w not in AMBIGUOUS_ROMAN:
            add(w, "hi")
    for w in MR_ROMAN:
        if w not in AMBIGUOUS_ROMAN:
            add(w, "mr")
    for i, (h, m) in enumerate(zip(_HI, _MR)):
        if normalize(h) != normalize(m):
            add(normalize(h), "hi")
            add(normalize(m), "mr")
    # words from the form itself: prompts and option synonyms, per language
    per_lang: dict[str, set[str]] = {lang: set() for lang in LANGS}
    for f in get_form(key)["fields"]:
        for lang in LANGS:
            per_lang[lang].update(normalize(f["prompts"][lang]).split())
            for o in f.get("options", []):
                for syn in o.get("synonyms", {}).get(lang, []):
                    per_lang[lang].update(normalize(syn.lstrip("*")).split())
    for lang, toks in per_lang.items():
        others = set().union(*(per_lang[o] for o in LANGS if o != lang))
        for tok in toks - others:
            if lang == "en" and (not tok.isascii() or tok in ROMAN):
                continue  # romanised Hindi/Marathi words inside English synonym lists are not English
            add(tok, lang)
    shared_dev = set(normalize(w) for w in ["रोज", "का", "हो"])  # mr+hi both use these
    return {t: next(iter(ls)) for t, ls in votes.items() if len(ls) == 1 and t not in shared_dev}


def detect(text: str, form: FormSpec | None = None) -> dict[str, Any]:
    """Return {"lang": dominant or None, "languages": [...], "mixed": bool, "counts": {...}, "confidence": float}."""
    lex = lexicon(form)
    counts: Counter[str] = Counter()
    script = Counter()
    for tok in normalize(text).split():
        if any("ऀ" <= ch <= "ॿ" for ch in tok):
            script["deva"] += 1
        elif tok.isascii() and tok.isalpha():
            script["latin"] += 1
        lang = lex.get(tok)
        if lang:
            counts[lang] += 1
    total = sum(counts.values())
    if total == 0:
        return {"lang": None, "languages": [], "mixed": False, "counts": {}, "confidence": 0.0, "script": dict(script)}
    ranked = counts.most_common()
    dominant, top = ranked[0]
    if len(ranked) > 1 and ranked[1][1] == top:
        # tie: prefer the script majority (Devanagari tie between hi/mr stays undecided)
        tied = [lang for lang, c in ranked if c == top]
        if "en" in tied and script["latin"] > script["deva"]:
            dominant = "en"
        elif "en" in tied and script["deva"] > script["latin"]:
            dominant = next(lang for lang in tied if lang != "en")
        else:
            dominant = None  # genuinely undecided
    languages = [lang for lang, c in ranked if c >= 1]
    mixed = len(languages) > 1
    return {"lang": dominant, "languages": languages, "mixed": mixed, "counts": dict(counts),
            "confidence": round(top / total, 2) if dominant else 0.0, "script": dict(script)}


def label(det: dict[str, Any]) -> str:
    """Short tag for the UI, e.g. 'MR', 'HI+EN'."""
    return "+".join(lang.upper() for lang in det.get("languages", [])) or "?"


def form_languages(form: FormSpec | None = None) -> tuple[str, ...]:
    return tuple(current_form(form).get("languages", LANGS))
