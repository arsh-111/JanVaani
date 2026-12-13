"""Text normalisation and number parsing for Marathi / Hindi / English (incl. code-mixed speech)."""
from __future__ import annotations

import re
import unicodedata

DEV_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
_PUNCT = re.compile(r"[\s,.;:!?।॥\"'‘’“”()\[\]{}<>/\\|_*~`+=]+")  # curly quotes too: "don’t" -> "don t"


def normalize(text: str) -> str:
    """Lower-case, NFC, Devanagari digits -> ASCII, drop nukta, chandrabindu -> anusvara, strip punctuation."""
    t = unicodedata.normalize("NFC", text or "").lower().translate(DEV_DIGITS)
    t = unicodedata.normalize("NFD", t).replace("़", "")  # nukta (ज़ -> ज)
    t = unicodedata.normalize("NFC", t).replace("ँ", "ं")  # ँ -> ं
    t = t.replace("-", " ")
    return _PUNCT.sub(" ", t).strip()


def tokens(text: str) -> list[str]:
    return normalize(text).split()


def find_phrase(toks: list[str], phrase_toks: list[str], used: set[int]) -> int | None:
    """Return start index of phrase in toks (whole-token match, not overlapping already-used tokens)."""
    n = len(phrase_toks)
    if n == 0:
        return None
    for i in range(len(toks) - n + 1):
        if toks[i:i + n] == phrase_toks and not any(j in used for j in range(i, i + n)):
            return i
    return None


# ---------------------------------------------------------------- numbers
_EN_UNITS = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_EN_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fourty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}

_HI = ("शून्य एक दो तीन चार पांच छह सात आठ नौ दस ग्यारह बारह तेरह चौदह पंद्रह सोलह सत्रह अठारह उन्नीस बीस "
       "इक्कीस बाईस तेईस चौबीस पच्चीस छब्बीस सत्ताईस अट्ठाईस उनतीस तीस इकतीस बत्तीस तैंतीस चौंतीस पैंतीस छत्तीस "
       "सैंतीस अडतीस उनतालीस चालीस इकतालीस बयालीस तैंतालीस चवालीस पैंतालीस छियालीस सैंतालीस अडतालीस उनचास पचास "
       "इक्यावन बावन तिरपन चौवन पचपन छप्पन सत्तावन अट्ठावन उनसठ साठ इकसठ बासठ तिरसठ चौंसठ पैंसठ छियासठ सडसठ "
       "अडसठ उनहत्तर सत्तर इकहत्तर बहत्तर तिहत्तर चौहत्तर पचहत्तर छिहत्तर सतहत्तर अठहत्तर उन्यासी अस्सी इक्यासी "
       "बयासी तिरासी चौरासी पचासी छियासी सतासी अट्ठासी नवासी नब्बे इक्यानवे बानवे तिरानवे चौरानवे पचानवे छियानवे "
       "सत्तानवे अट्ठानवे निन्यानवे सौ").split()
_MR = ("शून्य एक दोन तीन चार पाच सहा सात आठ नऊ दहा अकरा बारा तेरा चौदा पंधरा सोळा सतरा अठरा एकोणीस वीस "
       "एकवीस बावीस तेवीस चोवीस पंचवीस सव्वीस सत्तावीस अठ्ठावीस एकोणतीस तीस एकतीस बत्तीस तेहेतीस चौतीस पस्तीस "
       "छत्तीस सदतीस अडतीस एकोणचाळीस चाळीस एक्केचाळीस बेचाळीस त्रेचाळीस चव्वेचाळीस पंचेचाळीस सेहेचाळीस "
       "सत्तेचाळीस अठ्ठेचाळीस एकोणपन्नास पन्नास एक्कावन्न बावन्न त्रेपन्न चोपन्न पंचावन्न छप्पन्न सत्तावन्न "
       "अठ्ठावन्न एकोणसाठ साठ एकसष्ट बासष्ट त्रेसष्ट चौसष्ट पासष्ट सहासष्ट सदुसष्ट अडुसष्ट एकोणसत्तर सत्तर "
       "एकाहत्तर बहात्तर त्र्याहत्तर चौऱ्याहत्तर पंच्याहत्तर शहात्तर सत्याहत्तर अठ्ठ्याहत्तर एकोणऐंशी ऐंशी "
       "एक्याऐंशी ब्याऐंशी त्र्याऐंशी चौऱ्याऐंशी पंच्याऐंशी शहाऐंशी सत्त्याऐंशी अठ्ठ्याऐंशी एकोणनव्वद नव्वद "
       "एक्याण्णव ब्याण्णव त्र्याण्णव चौऱ्याण्णव पंच्याण्णव शहाण्णव सत्त्याण्णव अठ्ठ्याण्णव नव्व्याण्णव शंभर").split()

NUMBER_WORDS: dict[str, int] = {}
for _i, _w in enumerate(_EN_UNITS):
    NUMBER_WORDS[_w] = _i
NUMBER_WORDS.update(_EN_TENS)
NUMBER_WORDS["hundred"] = 100
for _lst in (_HI, _MR):
    for _i, _w in enumerate(_lst):
        NUMBER_WORDS.setdefault(normalize(_w), _i)
NUMBER_WORDS.update({"पाँच": 5, "पांच": 5, "छः": 6, "नव": 9})
NUMBER_WORDS = {normalize(k): v for k, v in NUMBER_WORDS.items()}

DIGIT_WORDS = {k: v for k, v in NUMBER_WORDS.items() if v <= 9}
DIGIT_WORDS["oh"] = 0
DOUBLE_WORDS = {"double", "डबल"}
TRIPLE_WORDS = {"triple", "ट्रिपल"}
INCH_WORDS = {"inch", "inches", "इंच"}

_NUM_RE = re.compile(r"(\d+(?:\.\d+)?)(?:\s*([^\s\d.,/:;()+\-]+))?")  # a number, and the word after it

# Amount words spoken after a number: "14 lakh", "14 LPA", "1.5 crore", "चौदा लाख", "50 हजार".
MULTIPLIERS = {normalize(k): v for k, v in {
    "thousand": 1e3, "thousands": 1e3, "k": 1e3, "hazar": 1e3, "hazaar": 1e3, "hajar": 1e3, "हजार": 1e3, "हज़ार": 1e3,
    "lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5, "laakh": 1e5, "lakh's": 1e5, "lpa": 1e5, "लाख": 1e5,
    "million": 1e6, "crore": 1e7, "crores": 1e7, "cr": 1e7, "karod": 1e7, "करोड़": 1e7, "करोड": 1e7, "कोटी": 1e7,
}.items()}


def _scaled(pairs: list[tuple[float, str]]) -> list[float]:
    """(number, word after it) -> amounts; '14 lakh 50 thousand' is one amount, 14,50,000."""
    out: list[float] = []
    last = 0.0  # multiplier of the previous amount, to join "lakh ... thousand" into one
    for n, word in pairs:
        m = MULTIPLIERS.get(normalize(word).split()[0] if normalize(word) else "", 0.0)
        v = round(n * m, 2) if m else n
        if m and out and last > m:
            out[-1] += v
        else:
            out.append(v)
        last = m
    return out


def parse_numbers(text: str) -> list[float]:
    """All numbers mentioned: digit sequences first, otherwise number words (incl. 'forty five'), each scaled by an
    amount word after it ('14 LPA' -> 1400000)."""
    norm = normalize(text)
    # Normalization strips punctuation, including the decimal point in a measurement.
    digits = re.sub(r"(?<=\d),(?=\d\d)", "", text.translate(DEV_DIGITS))  # "14,00,000" is one number
    found = [(float(n), w) for n, w in _NUM_RE.findall(digits)]
    if found:
        return _scaled(found)
    out: list[tuple[float, str]] = []
    toks = norm.split()
    i = 0
    while i < len(toks):
        t = toks[i]
        if t in _EN_TENS and i + 1 < len(toks) and toks[i + 1] in NUMBER_WORDS and NUMBER_WORDS[toks[i + 1]] < 10:
            out.append((_EN_TENS[t] + NUMBER_WORDS[toks[i + 1]], toks[i + 2] if i + 2 < len(toks) else ""))
            i += 2
            continue
        if t in NUMBER_WORDS:
            out.append((float(NUMBER_WORDS[t]), toks[i + 1] if i + 1 < len(toks) else ""))
        i += 1
    return _scaled(out)


def parse_digit_string(text: str) -> str:
    """Spoken phone/ID numbers: '98 nine eight double five ...' -> '9898 55...'."""
    norm = normalize(text)
    digits: list[str] = []
    repeat = 1
    for t in norm.split():
        if t in DOUBLE_WORDS:
            repeat = 2
            continue
        if t in TRIPLE_WORDS:
            repeat = 3
            continue
        if t.isdigit():
            digits.append(t[0] * repeat + t[1:] if repeat > 1 else t)
        elif t in DIGIT_WORDS:
            digits.append(str(DIGIT_WORDS[t]) * repeat)
        repeat = 1
    return "".join(digits)


def has_any(text: str, words: set[str]) -> bool:
    return bool(set(normalize(text).split()) & words)
