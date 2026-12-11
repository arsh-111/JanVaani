"""Who said what: classify each utterance of an ASHA <-> family conversation.

Streaming STT gives no speaker labels (no diarization), so JanVaani decides from *what* is said:
  * the ASHA asks: question form (`?`, का / क्या / what / do you ...) or an imperative (सांगा / बताइए / tell me),
    and the topic matches a CBAC question (any language, paraphrased, any order);
  * the family answers: everything else that is not a filler ("ठीक आहे", "OK").
One STT segment can hold both turns ("तुमचं वय किती? बावन्न"), so text is split at question marks first.
The ASHA can always flip a label in the UI if this guess is wrong.
"""
from __future__ import annotations

import difflib
import math
import re
from functools import lru_cache
from typing import Any

from .forms import LANGS, FormSpec, askable, current_form, get_form
from .textnorm import NUMBER_WORDS, normalize

# question / request markers (normalised: nukta removed, chandrabindu -> anusvara)
INTERROGATIVE = {normalize(w) for w in """
का काय किती कोणते कोणता कोणती कोणाला कोणी कुठे कसे कसा कशी केव्हा कशाने
क्या कितना कितनी कितने कौन कौनसा कौनसी कहां कहाँ कैसे कैसा कब किसको किसी
what how which who whom where when whether do does did are is have has can could any tell
""".split()}
REQUEST = {normalize(w) for w in """सांगा सांग सांगाल बताइए बताइये बताओ बताएं बताये बताना बोलिए tell say please""".split()}
LEADING_EN = {"do", "does", "did", "are", "is", "have", "has", "can", "could", "any", "what", "how", "which", "who",
              "where", "when", "tell"}
FILLERS = {normalize(w) for w in """ठीक आहे|ठीक है|बरं|बर|अच्छा|हम्म|हां हां|ok|okay|alright|thank you|thanks|धन्यवाद|
चला|चलो|पुढे|अगला|हो का|अच्छा जी|बरं बरं|right|fine""".replace("\n", "").split("|")}

STOPWORDS = {normalize(w) for w in """
आहे आहेत आहात आहेस होते होता होती होतो तुम्ही तुम्हाला तुमचे तुमचा तुमची तुमच्या तुमचं आपण आपले मी मला माझे माझा
आणि किंवा की हे ते ती तो या ला ना च पण जास्त कमी कधी काही कोणतीही कोणत्याही कोणताही करता करतो करते आत
है हैं था थी थे आप आपका आपकी आपके आपको मैं मुझे मेरा मेरी और या कि यह वह में से को का की के पर हो भी कोई कुछ
करते करती करता कभी ज़्यादा ज्यादा अधिक कम सप्ताह
you your yours the a an of in on at to for or and is are do does did have has any some with from than more less
been being be by it its this that there their them me my i we our
""".split()} | INTERROGATIVE | REQUEST | set(NUMBER_WORDS)
# answer words never identify a topic ("नाही" appears in some prompts, but in speech it is an answer)
STOPWORDS |= {normalize(w) for w in """हो होय नाही नाय नको हाँ हां नहीं नही जी yes no yeah nope haan nahi ho
रोज दररोज रोज़ daily never sometimes आठवडे आठवड्यांपेक्षा हफ्ते हफ़्ते weeks week दिवस दिन days""".split()}

# paraphrase hints so the ASHA does not have to read the form word for word
HINTS: dict[str, str] = {
    "name": "नाव नाम name naam nav naav naam",
    "identifier": "आधार aadhaar aadhar uid मतदार voter कार्ड card ओळखपत्र पहचान नंबर number क्रमांक",
    "age": "वय उम्र age umar वर्षांचे वर्षांची साल years old vay vayas umar umr",
    "sex": "लिंग gender sex स्त्री पुरुष महिला male female",
    "health_insurance_scheme": "विमा बीमा insurance आयुष्मान ayushman योजना scheme कार्ड pmjay",
    "telephone": "मोबाईल मोबाइल फोन फोन नंबर phone mobile number क्रमांक नंबर mobile phone",
    "address": "पत्ता पता address राहता रहते गाव patta pata",
    "a2_tobacco": "धूम्रपान smoke smoking बिडी बीड़ी सिगारेट सिगरेट तंबाखू तंबाकू गुटखा खैनी मावा tobacco gutka khaini bidi beedi tambakhu tambaku cigarette",
    "a3_alcohol": "दारू शराब alcohol drink daru sharab पिता पीते daaru",
    "a4_waist": "कंबर कंबरेचा कमर waist घेर माप measurement सेंटीमीटर सेमी cm centimeter centimetre इंच inch inches kambar kamar",
    "a5_activity": "व्यायाम कसरत exercise चालणे walking walk शारीरिक physical activity मिनिटे मिनट minutes",
    "a6_family_history": "बीपी रक्तदाब मधुमेह शुगर डायबिटीज हृदय heart bp diabetes sugar कुटुंबात परिवार family",
    "b1_breathless": "दम श्वास सांस breath breathing breathless धाप dam saans shwas",
    "b1_cough_2wk": "खोकला खांसी cough khokla khansi khasi",
    "b1_blood_sputum": "थुंकी बलगम sputum रक्त खून blood बेडका",
    "b1_fever_2wk": "ताप बुखार fever taap tap bukhar",
    "b1_weight_loss": "वजन वज़न weight vajan vazan wajan",
    "b1_night_sweats": "घाम पसीना sweat sweats gham pasina",
    "b1_anti_tb_drugs": "औषध औषधे दवा दवाई गोळ्या medicine medicines drugs tablets उपचार इलाज treatment सध्या अभी currently",
    "b1_family_tb": "कुटुंबात परिवार family घरात घरी घर घरमें टीबी क्षयरोग tb कोणाला किसी someone anyone",
    "b1_tb_history": "पूर्वी आधी कधी पहले कभी past history ever before झाला हुई था टीबी क्षयरोग tb",
    "b1_fits": "फिट झटके दौरे मिर्गी fits seizure zatke jhatke daure",
    "b1_mouth_opening": "तोंड मुंह mouth उघडण्यास खोलने open opening",
    "b1_mouth_ulcer": "व्रण छाला ulcer गाठ गांठ जखम तोंडात मुंह",
    "b1_voice_change": "आवाज आवाज़ voice awaaz aawaj",
    "b1_skin_patch": "त्वचा त्वचेवर चट्टा धब्बा skin patch डाग",
    "b1_grip_difficulty": "बोटांनी उंगलियों fingers पकड grip धरण्यास",
    "b1_sensation_loss": "तळहात हथेली तळपाय तलवे palm sole संवेदना sensation बधिर सुन्न numb",
    "b2_breast_lump": "स्तन breast गाठ गांठ lump",
    "b2_nipple_discharge": "स्तनाग्र निप्पल nipple स्राव discharge",
    "b2_breast_shape": "स्तनाच्या स्तन आकार shape size",
    "b2_bleeding_between": "पाळी माहवारी periods मासिक between",
    "b2_bleeding_menopause": "रजोनिवृत्ती menopause पाळी बंद",
    "b2_bleeding_intercourse": "संभोग intercourse संबंध",
    "b2_foul_discharge": "योनी योनि vaginal दुर्गंधी दुर्गंध foul smell",
    "c_cooking_fuel": "स्वयंपाक खाना पकाने cooking इंधन fuel चूल चूल्हा गॅस गैस लाकूड लकड़ी chul chulha swayampak",
    "c_occupational": "काम कामाच्या work occupation धूर धुआं smoke धूळ धूल dust कारखाना भट्टी",
}

TOPIC_MIN = 2.2
# answers that are self-evident without a question: personal details, and a measurement with its unit ("92 cm")
PERSONAL = {"name", "identifier", "age", "sex", "health_insurance_scheme", "telephone", "address", "a4_waist"}  # minimum keyword evidence to say "this is about field X"


def _tokens(text: str) -> list[str]:
    return [t for t in normalize(text).split() if not t.isdigit()]


def _matchable(f: dict[str, Any]) -> bool:
    """Questions speech is matched against. A household block's questions are the same for every member: only
    member 1's copy is matched; the session then moves the match to the member being interviewed."""
    return askable(f) and f.get("member", 1) == 1


def topic_index(form: FormSpec | None = None) -> tuple[dict[str, dict[str, float]], dict[str, float]]:
    return _topic_index(current_form(form).key)


@lru_cache(maxsize=16)
def _topic_index(key: str) -> tuple[dict[str, dict[str, float]], dict[str, float]]:
    """field -> {keyword: weight}; IDF over the questions so distinctive words (खोकला, घाम) count most."""
    raw: dict[str, set[str]] = {}
    for f in get_form(key)["fields"]:
        if not _matchable(f) or f["section"] == "general":
            continue
        words = set(_tokens(HINTS.get(f["id"], "") + " " + " ".join(f.get("hints", []))))
        for lang in LANGS:
            words |= set(_tokens(f["prompts"][lang])) | set(_tokens(f["label"][lang]))
        raw[f["id"]] = {w for w in words if w not in STOPWORDS and len(w) > 1}
    n = len(raw)
    df: dict[str, int] = {}
    for ws in raw.values():
        for w in ws:
            df[w] = df.get(w, 0) + 1
    idf = {w: math.log(1 + n / c) for w, c in df.items()}
    return {fid: {w: idf[w] for w in ws} for fid, ws in raw.items()}, idf


def _hit(tok: str, kw: str) -> bool:
    if tok == kw:
        return True
    # Marathi/Hindi inflection: खोकला / खोकल्याचा, आवाज / आवाजात — shared stem of >= 4 characters
    short, long_ = (tok, kw) if len(tok) <= len(kw) else (kw, tok)
    return len(short) >= 4 and long_.startswith(short[:max(4, len(short) - 1)])


def topic_scores(text: str, form: FormSpec | None = None) -> list[tuple[str, float]]:
    toks = [t for t in _tokens(text) if t not in STOPWORDS]
    index, _ = topic_index(form)
    out = []
    for fid, kws in index.items():
        s = sum(w for kw, w in kws.items() if any(_hit(t, kw) for t in toks))
        if s > 0:
            out.append((fid, round(s, 2)))
    return sorted(out, key=lambda x: -x[1])


def _bare_prompt(f: dict[str, Any], lang: str) -> str:
    """A member's question without its "Person k:" lead (the worker says just the question)."""
    p = f["prompts"][lang]
    return p.split(": ", 1)[1] if f.get("member") and ": " in p else p


def prompt_similarity(text: str, form: FormSpec | None = None) -> tuple[str | None, float]:
    norm = normalize(text)
    best, best_r = None, 0.0
    if len(norm) < 8:
        return None, 0.0
    for f in current_form(form)["fields"]:
        if not _matchable(f):
            continue
        for lang in LANGS:
            r = difflib.SequenceMatcher(None, norm, normalize(_bare_prompt(f, lang))).ratio()
            if r > best_r:
                best, best_r = f["id"], r
    return best, round(best_r, 2)


def is_question_form(text: str) -> bool:
    if "?" in text or "？" in text:
        return True
    toks = normalize(text).split()
    if not toks:
        return False
    if toks[-1] in ("का", "ना") or toks[0] in LEADING_EN:
        return True
    return bool(set(toks) & (INTERROGATIVE - {"का", "is", "are", "do", "have", "has", "any", "can"} | REQUEST))


GREETINGS = {normalize(w) for w in "नमस्कार नमस्ते namaste namaskar रामराम".split()}


def is_filler(text: str) -> bool:
    n = normalize(text)
    if n.split() and n.split()[0] in GREETINGS:  # "नमस्कार, मी आशा ताई" — small talk, not an answer
        return True
    return n in FILLERS or (len(n.split()) <= 2 and any(n == f or n.startswith(f + " ") for f in FILLERS))


SENT_SPLIT = re.compile(r"(?<=[.?!।？])\s+")


def split_turns(text: str) -> list[str]:
    """Split one STT segment into conversational turns: every question/request sentence is its own turn,
    consecutive statements stay together (an answer split into two sentences is still one answer).
    'तुमचं वय किती? बावन्न वर्षे.' -> ['तुमचं वय किती?', 'बावन्न वर्षे.']
    'हो. तुम्हाला ताप आहे का? नाही.' -> ['हो.', 'तुम्हाला ताप आहे का?', 'नाही.']"""
    turns: list[str] = []
    buf: list[str] = []
    for sent in (x.strip() for x in SENT_SPLIT.split(text.strip())):
        if not sent:
            continue
        if is_question_form(sent):
            if buf:
                turns.append(" ".join(buf))
                buf = []
            turns.append(sent)
        else:
            buf.append(sent)
    if buf:
        turns.append(" ".join(buf))
    return turns


def classify(text: str, form: FormSpec | None = None) -> dict[str, Any]:
    """-> {"speaker": "asha"|"family"|"filler", "field_id": str|None, "reason": str, ...}"""
    form = current_form(form)
    pid, ratio = prompt_similarity(text, form)
    topics = topic_scores(text, form)
    q = is_question_form(text)
    top_fid, top_score = topics[0] if topics else (None, 0.0)
    second = topics[1][1] if len(topics) > 1 else 0.0
    # wording similarity wins unless the topic words clearly point elsewhere ("Have you ever had TB?" vs "...fits?")
    if ratio >= 0.72 and (top_score < TOPIC_MIN or dict(topics).get(pid, 0.0) >= top_score):
        return {"speaker": "asha", "field_id": pid, "reason": "matches question wording", "score": ratio}
    if q and top_score >= TOPIC_MIN and top_score - second >= 0.3:
        return {"speaker": "asha", "field_id": top_fid, "reason": "question about this topic", "score": top_score}
    if q:
        return {"speaker": "asha", "field_id": None, "reason": "question form, topic unclear", "score": top_score,
                "candidates": [f for f, _ in topics[:3]]}
    if is_filler(text):
        return {"speaker": "filler", "field_id": None, "reason": "acknowledgement", "score": 0.0}
    # A statement can be mapped without an open question ("volunteered") only when it is unambiguous:
    # personal details ("माझं वय बावन्न") on one keyword; health items need much stronger evidence, because
    # "मला शुगर पण आहे" (I have sugar) is NOT "family history of diabetes".
    need = TOPIC_MIN + 1 if top_fid in PERSONAL else 3 * TOPIC_MIN
    return {"speaker": "family", "field_id": top_fid if top_score >= need and top_score - second >= 0.3 else None,
            "reason": "statement / answer", "score": top_score,
            # strongest topic even below the "volunteered" bar: used to spot a mis-punctuated ASHA question
            "topic": top_fid if top_score >= TOPIC_MIN and top_score - second >= 0.3 else None}
