"""Turn what `analyze()` read from the official PDF into the questionnaire the app runs on, plus the fill layout.

The PDF decides *which* questions exist, their order, sections, wording, answer options, scores, bands, the
high-risk threshold, Women-only skip logic and the */** TB flags. The lexicon (forms/lexicon/cbac_lexicon.json)
is only a translation memory: for each question read from the PDF the closest lexicon concept supplies the stable
field id, spoken Marathi/Hindi/English prompts, answer synonyms and validation ranges. A question the lexicon does
not know still becomes a field (English prompt generated from the PDF text; Marathi/Hindi via the optional
translator, else English). Lexicon concepts the PDF does not contain are dropped.

Output (same schema the rest of the app already uses):
  form.json    the questionnaire
  layout.json  field id -> where its answer goes on the official PDF (pages, rectangles in PyMuPDF points)
  report.json  what was read and how each question was matched, for review in the UI
"""
from __future__ import annotations

import copy
import json
import re
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Callable

from ..forms import FORMS_DIR, LANGS
from ..forms.groups import TITLE as MEMBER_TITLE

LEXICON = FORMS_DIR / "lexicon" / "cbac_lexicon.json"
MATCH_MIN = 0.5
Translator = Callable[[str, str], "str | None"]

_STOP = {"the", "of", "in", "a", "an", "for", "to", "any", "your", "you", "do", "is", "are", "or", "and", "with",
         "has", "have", "that", "such", "as", "what", "on", "from", "if", "be", "there", "this", "no", "yes"}
_IDS = {"abha_number", "abha_address", "lgd_code", "hfr_id"}
_KIND_TYPES = {"text": {"text", "int", "number", "date", "phone", "identifier", "choice", "yesno"} | _IDS,
               "scored": {"choice", "yesno", "derived", "number"},
               "yesno": {"yesno"},
               "circle": {"multi"},
               "options": {"choice"},  # printed option cells; numbers / ranges ("2 | 3 | 4+") allow int / number
               "choice": set()}  # fillable radio / combo box: keeps the PDF's own options, never a lexicon concept
_WIDGET_TYPES = {"text": {"text", "int", "number", "date", "phone", "identifier"} | _IDS, "checkbox": {"yesno"}}
# answer boxes read from a drawn form (roster.py): what each kind of box can hold
_SLOT_TYPES = {"text": {"text"}, "digits": {"int", "number"}, "date": {"date"}, "code": {"choice", "yesno"},
               "codes": set()}
COUNT_FIELD = "household_size"


def _allowed(it: dict[str, Any]) -> set[str]:
    if it.get("widget"):
        return _WIDGET_TYPES.get(it["widget"]["wtype"], set())
    if it["kind"] == "slot":
        return set() if it.get("serial") else _SLOT_TYPES.get(it["answer"], set())
    if it["kind"] == "options" and option_ranges(it):
        return {"int", "number"}
    return _KIND_TYPES[it["kind"]]
# Concept keys that belong to the lexicon's own form (CBAC) and must not travel to another form's matched fields.
_FORM_SPECIFIC = ("warn_below", "warn_text", "warn_phrase")


# ------------------------------------------------------------------ text helpers
def norm(s: str) -> str:
    s = s.lower().replace("’", "'")
    s = re.sub(r"^\s*[a-z]?\d+\s*[.)]\s*", "", s)  # "1." / "A1." numbering
    s = re.sub(r"[^a-z0-9ऀ-ॿ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def tokens(s: str) -> set[str]:
    return {w for w in norm(s).split() if w not in _STOP}


def similarity(a: str, b: str) -> float:
    na, nb = norm(a), norm(b)
    if not na or not nb:
        return 0.0
    ratio = SequenceMatcher(None, na, nb).ratio()
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return ratio
    inter = len(ta & tb)
    jacc = inter / len(ta | tb)
    contain = inter / min(len(ta), len(tb)) if min(len(ta), len(tb)) >= 2 else 0.0
    return max(ratio, jacc, 0.9 * contain)


def slug(s: str, n: int = 32) -> str:
    return re.sub(r"_+", "_", re.sub(r"[^a-z0-9]+", "_", norm(s)))[:n].strip("_") or "field"


_HOW_TO_FILL = re.compile(r"\(\s*(please\s+)?(circle|tick|mark|select|choose|encircle)\b[^)]*\)", re.I)


def clean_label(s: str) -> str:
    """'4. Number of family members (circle any one)' -> 'Number of family members': the question, without its
    number or the instruction to the person filling the paper ("(in years)" stays: it is part of the question)."""
    s = _HOW_TO_FILL.sub("", re.sub(r"^\s*\d+\s*\.\s*", "", s))
    return re.sub(r"\s+", " ", s).strip()


def _num(s: str) -> list[int]:
    return [int(x) for x in re.findall(r"\d+", s)]


def parse_band(text: str) -> dict[str, int] | None:
    """'30-39 years' -> 30..39, '≥ 50 years' -> 50.., '80 cm or less' -> ..80, 'More than 90 cm' -> 91.."""
    t = text.lower()
    n = _num(t)
    if not n:
        return None
    if re.search(r"\d+\s*-\s*\d+", t) and len(n) >= 2:
        return {"min": n[0], "max": n[1]}
    if re.search(r"or less|or below|less than or|≤|<=|upto|up to", t):
        return {"min": 0, "max": n[0]}
    if re.search(r"less than|below|<", t):
        return {"min": 0, "max": n[0] - 1}
    if re.search(r"≥|>=|or more|or above|and above|(?:\d\s*\+\s*$)", t):  # "4+" = 4 or more
        return {"min": n[0], "max": 999}
    if re.search(r"more than|above|greater than|>", t):
        return {"min": n[0] + 1, "max": 999}
    return None


def option_ranges(it: dict[str, Any]) -> list[dict[str, int]] | None:
    """Printed options that are all numbers or ranges ("2 | 3 | 4+", "0-1 | 2-5 | More than 5"): the range each
    one stands for, in order. None when any option is a word: then they are choices."""
    out = []
    for o in it.get("options", []):
        t = o["text"].strip()
        if re.fullmatch(r"\d+", t):
            out.append({"min": int(t), "max": int(t)})
            continue
        b = parse_band(t)
        if b is None:
            return None
        out.append({"min": b.get("min", 0), "max": b.get("max", 999)})
    return out or None


# ------------------------------------------------------------------ lexicon
def load_lexicon(path: Path = LEXICON) -> dict[str, Any]:
    lex = json.loads(path.read_text(encoding="utf-8"))
    sets = lex.get("option_sets", {})
    for f in lex["fields"]:
        if "options_ref" in f:
            f["options"] = copy.deepcopy(sets[f["options_ref"]])
            for opt in f["options"]:
                if "score_map" in f:
                    opt["score"] = f["score_map"].get(opt["value"], 0)
                for lang, words in f.get("extra_synonyms", {}).get(opt["value"], {}).items():
                    opt["synonyms"].setdefault(lang, []).extend(words)
    return lex


def _concept_texts(c: dict[str, Any]) -> list[str]:
    return [c["label"]["en"], c.get("prompts", {}).get("en", ""), *c.get("pdf_match", [])]


def _section_id(title: str, lex: dict[str, Any]) -> str | None:
    t = norm(title)
    for s in lex["sections"]:
        if any(norm(m) and re.search(rf"(^|\s){re.escape(norm(m))}(\s|$)", t) for m in s.get("match", [])):
            return s["id"]
    return None


# ------------------------------------------------------------------ build
def build(analysis: dict[str, Any], translate: Translator | None = None,
          lexicon: dict[str, Any] | None = None) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    lex = lexicon or load_lexicon()
    concepts = {c["id"]: c for c in lex["fields"]}
    # Is this PDF the lexicon's own form (the CBAC)? Only then do its form-specific rules (target-group warning,
    # referral actions, short title, form id) apply; any other form borrows just wording, prompts and synonyms.
    known_form = bool(analysis.get("title")) and similarity(analysis["title"], lex.get("title", {}).get("en", "")) >= 0.6
    report: dict[str, Any] = {"pages": analysis["pages"], "matched": [], "generated": [], "unused_lexicon": [],
                              "translated": [], "warnings": []}

    def tr(text: str) -> dict[str, str]:
        out = {"en": text}
        for lang in LANGS:
            if lang == "en":
                continue
            got = None
            if translate:
                try:
                    got = translate(text, lang)
                except Exception as e:  # noqa: BLE001  translation is a convenience, never a blocker
                    report["warnings"].append(f"translation to {lang} failed: {e}")
            out[lang] = got or text
            if got:
                report["translated"].append({"text": text, "lang": lang})
        return out

    # sections (in PDF order); "Part B" style parents that only group sub-sections are kept as titles only
    sections: list[dict[str, Any]] = []
    sec_of_title: dict[str, str] = {}
    for s in analysis["sections"]:
        sid = _section_id(s["title"], lex) or slug(s["title"], 16)
        sec_of_title[s["title"]] = sid
        if any(x["id"] == sid for x in sections):
            continue
        known = next((x for x in lex["sections"] if x["id"] == sid), None)
        title = dict(known["title"]) if known else tr(s["title"])
        title["en"] = s["title"]
        sections.append({"id": sid, "title": title, "page": s["page"]})

    items = [it for it in analysis["items"] if it["kind"] != "total"]

    # match every PDF question to its closest compatible lexicon concept (greedy, best pairs first)
    pairs = []
    for i, it in enumerate(items):
        sid = sec_of_title.get(it.get("section", ""))
        allowed = _allowed(it)
        for cid, c in concepts.items():
            if c["type"] not in allowed:
                continue
            if sid and any(x["id"] == sid for x in lex["sections"]) and c["section"] != sid:
                continue
            score = max(similarity(it["label"], t) for t in _concept_texts(c) if t)
            if score >= MATCH_MIN and (known_form or _fits(it, c, score)):
                pairs.append((score, i, cid))
    pairs.sort(reverse=True)
    match: dict[int, tuple[str, float]] = {}
    used: set[str] = set()
    for score, i, cid in pairs:
        if i in match or cid in used:
            continue
        match[i] = (cid, score)
        used.add(cid)

    notes = analysis.get("notes", [])
    star_note = next((n["text"] for n in notes if re.match(r"^\*\s*if", n["text"], re.I)), None)
    dstar_note = next((n["text"] for n in notes if re.match(r"^\*\*\s*if", n["text"], re.I)), None)
    refer_note = next((n["text"] for n in notes if re.search(r"refer", n["text"], re.I) and "yes" in n["text"].lower()), None)
    thr_note = next((n for n in notes if re.search(r"score (above|more than|greater than|of)\s*\d+", n["text"], re.I)), None)
    threshold = int(re.search(r"(\d+)", thr_note["text"].split("score", 1)[1]).group(1)) if thr_note else None

    sex_id = next((cid for cid in used if concepts[cid]["type"] == "choice" and norm(concepts[cid]["label"]["en"]) == "sex"),
                  None)

    fields: list[dict[str, Any]] = []
    layout: dict[str, Any] = {}
    for i, it in enumerate(items):
        sid = sec_of_title.get(it.get("section", ""), "form")
        if i in match:
            cid, score = match[i]
            f = copy.deepcopy(concepts[cid])
            f.pop("options_ref", None)
            f.pop("score_map", None)
            f.pop("extra_synonyms", None)
            f.pop("pdf_match", None)
            if not known_form:  # scores, flags and target-group rules come from this PDF, not from the CBAC
                for k in ("scored", "symptom", "flags", "bands", "bands_by_sex", "prefill"):
                    f.pop(k, None)
                for k in _FORM_SPECIFIC:
                    f.get("validation", {}).pop(k, None)
                for o in f.get("options", []):
                    o.pop("score", None)
            f["label"] = {**f["label"], "en": clean_label(it["label"])}
            report["matched"].append({"field_id": cid, "pdf_label": it["label"], "page": it["page"] + 1,
                                      "score": round(score, 2)})
        else:
            f = _generated(it, sid, tr, lex, {x["id"] for x in fields})
            report["generated"].append({"field_id": f["id"], "pdf_label": it["label"], "page": it["page"] + 1,
                                        "type": f["type"]})
        f["section"] = sid
        f["pdf"] = {"page": it["page"], "label": it["label"]}
        if not known_form and not f.get("scored"):
            _suggest_worker(f, it["label"])
        if it["kind"] == "slot":
            if it.get("group"):
                f["group"] = it["group"]
            if it.get("help"):
                f["pdf"]["help"] = it["help"]
            if it.get("needs_review"):  # read by OCR: the supervisor checks it before publishing
                f["needs_review"] = True
                f["confidence"] = it.get("confidence")
        stitle = next((s["title"]["en"] for s in sections if s["id"] == sid), "")
        if re.search(r"\bwomen only\b|\bfemales? only\b", stitle, re.I) and sex_id:
            f["applies_if"] = {"field": sex_id, "equals": "F"}
        elif re.search(r"\bmen only\b|\bmales? only\b", stitle, re.I) and sex_id:
            f["applies_if"] = {"field": sex_id, "equals": "M"}
        if it["kind"] == "yesno" and not it.get("widget"):  # a Yes/No grid of symptoms (a checkbox is just yes/no)
            f["symptom"] = True
        if it["kind"] == "yesno" and not it.get("widget") and (star_note or dstar_note):  # footnote markers on the label decide TB flags
            lab = it["label"].rstrip()
            f["flags"] = ["tb_dstar"] if lab.endswith("**") and dstar_note else ["tb_star"] if lab.endswith("*") and star_note else []
        layout[f["id"]] = _place(it, f, report)
        fields.append(f)

    for f in fields:  # bands that differ by sex (CBAC waist) -> the generic form: bands chosen by another answer
        by_sex = f.pop("bands_by_sex", None)
        if by_sex and sex_id:
            f["bands_by"] = {"field": sex_id, "bands": by_sex}
        elif by_sex:
            report["warnings"].append(f"{f['id']}: bands depend on sex, but the form has no sex question")
    rows = (analysis.get("groups") or {}).get("member", {}).get("rows")
    if rows and any(f.get("group") == "member" for f in fields):
        hh = next((s["id"] for s in sections if s["title"]["en"] == "Household"), None)
        first = next(i for i, f in enumerate(fields) if f.get("group") == "member")
        fields.insert(first, {
            "id": COUNT_FIELD, "generated": True, "type": "int", "required": True, "section": hh or fields[first]["section"],
            "label": tr("Number of people in the household"),
            "prompts": tr("How many people usually live in this household?"),
            "validation": {"min": 1, "max": rows * 2}})
    with_fields = {f["section"] for f in fields}  # "Part B" only groups B1/B2: no questions of its own
    sections = [s for s in sections if s["id"] in with_fields]
    total = next((it for it in analysis["items"] if it["kind"] == "total"), None)
    if total:
        layout["_total"] = {"kind": "total", "page": total["page"], "rect": total["rect"]}
    for cid, c in concepts.items():
        if cid not in used:
            report["unused_lexicon"].append({"field_id": cid, "label": c["label"]["en"]})

    title = dict(lex.get("title", {})) if known_form else tr(analysis.get("title") or "Form")
    if analysis.get("title"):
        title["en"] = analysis["title"]
    short = dict(lex.get("short_title", {})) if known_form else tr(_short(title["en"]))
    scored = any(f.get("scored") for f in fields)
    notes_found = {"threshold": threshold is not None, "refer": refer_note is not None, "star": star_note is not None,
                   "dstar": dstar_note is not None}
    actions = [a for a in lex.get("scoring", {}).get("actions", [])
               if known_form and notes_found.get(a.get("requires_note", ""), True)]
    groups = []
    if any(f.get("group") == "member" for f in fields):
        groups.append({"id": "member", "count_field": COUNT_FIELD, "max": rows * 2, "rows": rows,
                       "title": dict(MEMBER_TITLE)})
    form = {
        "form_id": lex.get("form_id", "cbac") if known_form else slug(title["en"], 24),
        "short_title": short,
        "version": f"pdf-{analysis['sha256'][:10]}",
        "title": title,
        "languages": list(LANGS),
        "sections": sections,
        "option_sets": lex.get("option_sets", {}),
        "commands": lex.get("commands", {}),
        "scoring": {"enabled": scored or bool(actions),
                    "high_risk_above": threshold if threshold is not None else (4 if scored and known_form else None),
                    "threshold_from_pdf": threshold is not None, "actions": actions},
        "rules": {"high_risk": thr_note["text"] if thr_note else None, "refer_any_yes": refer_note,
                  "tb_star": star_note, "tb_dstar": dstar_note},
        "source": {"sha256": analysis["sha256"], "page_count": analysis["page_count"],
                   "form_pages": [p["page"] for p in analysis["pages"] if str(p.get("role", "")).startswith("form")]},
        "fields": fields,
    }
    if groups:
        form["groups"] = groups
    if not threshold and scored and known_form:
        report["warnings"].append("No 'score above N' sentence found: high-risk threshold defaulted to 4")
    ocr = analysis.get("ocr", {})
    scanned = [p["page"] + 1 for p in analysis["pages"] if str(p.get("role", "")).startswith("scanned")]
    if ocr.get("pages"):
        nums = ", ".join(str(p + 1) for p in ocr["pages"])
        report["warnings"].append(f"{'Page ' + nums + ' was' if len(ocr['pages']) == 1 else 'Pages ' + nums + ' were'} "
                                  "read with OCR: check every question and its wording before publishing")
    elif ocr.get("needed") and not ocr.get("available"):
        report["warnings"].append("This PDF is scanned (no text layer) and OCR is not installed: build the backend "
                                  "with WITH_OCR=true, or upload the digital / fillable version of the form")
    if any(it.get("widget") for it in items):
        report["warnings"].append("Fillable PDF: questions come from its own form fields; check the labels")
    report["summary"] = {"questions": len(fields), "matched": len(report["matched"]),
                         "generated": len(report["generated"]), "sections": [s["title"]["en"] for s in sections],
                         "high_risk_above": form["scoring"]["high_risk_above"], "scoring": form["scoring"]["enabled"],
                         "scanned_pages": scanned, "ocr_pages": [p + 1 for p in ocr.get("pages", [])],
                         "fillable": any(it.get("widget") for it in items),
                         "person_rows": rows if groups else None,
                         "per_person": sum(1 for f in fields if f.get("group") == "member")}
    return form, layout, report


def _short(title: str) -> str:
    """A short header title from a long form title: the text in brackets ("(CBAC)") or the first words."""
    m = re.search(r"\(([^)]{2,24})\)", title)
    if m:
        return m.group(1)
    words = title.split()
    return " ".join(words[:5]) + ("…" if len(words) > 5 else "")


# Label words -> (type, kind) for a question the lexicon does not know. First match wins; order matters
# ("date of birth" is a date, "name of the village" is a place, "facility name" is a facility).
_LABEL_TYPES = [
    (r"\bdate\b|\bdob\b|\bdd\s*/\s*mm", ("date", None)),
    (r"e-?mail", ("email", None)),
    (r"\bpin\s*(code)?\b|\bpincode\b|postal code|zip", ("pincode", None)),
    (r"phone|mobile|telephone|contact (no|number)", ("phone", None)),
    (r"abha\s*address|phr\s*address", ("abha_address", None)),
    (r"\babha\b|health\s*id|health account", ("abha_number", None)),
    (r"\blgd\b", ("lgd_code", None)),
    (r"\bhfr\b|facility\s*id", ("hfr_id", None)),
    (r"aadh?aa?r|\buid\b|voter id|epic", ("identifier", None)),
    (r"\bage\b|\bweight\b|\bheight\b|how many|number of|\bincome\b|\bamount\b|\bno\.? of\b", ("number", None)),
    (r"address", ("text", "address")),
    (r"\bphc\b|\bchc\b|hospital|health (centre|center|facility)|sub[- ]?cent|\bfacility\b|school|anganwadi", ("text", "facility")),
    (r"village|\btown\b|\bcity\b|\bdistrict\b|\btaluka\b|\bblock\b|\bstate\b|\bward\b", ("text", "place")),
    (r"\bname\b", ("text", "person_name")),
]


def _fits(it: dict[str, Any], c: dict[str, Any], score: float) -> bool:
    """Another form borrowing a lexicon concept (for its mr/hi prompts and synonyms): only a close match whose
    type agrees with what the label itself says ("Name of school" is not the respondent's name)."""
    if score < 0.75:
        return False
    if it["kind"] != "text" and not (it["kind"] == "slot" and it.get("answer") == "text"):
        return True
    typ, kind = field_type_from_label(it["label"])
    same = c["type"] == typ or {c["type"], typ} <= {"int", "number"}
    return same and (kind is None or c.get("kind") == kind)


# Questions the interviewer answers about themselves or the visit, recognised from the label (en / hi / mr).
# Only a suggestion: the supervisor confirms each one in the draft review before the form is published.
_NOT_WORKER = re.compile(r"head of|household|family|respondent|patient|beneficiary|father|mother|husband|wife|"
                         r"spouse|guardian|child|member|कुटुंब|परिवार|मुखिया|प्रमुख|लाभार्थी|रुग्ण|मरीज|पति|पत्नी|वडील|पिता|आई|माता", re.I)
_WORKER_RULES = [
    (r"\b(anm|mpw)\b", "user.mpw_anm_name"),
    (r"\b(asha|surveyor|interviewer|enumerator|investigator|field worker|health worker|volunteer)\b|आशा|सर्वेक्षक|"
     r"सर्वेक्षणकर्ता|स्वयंसेविका", "user.name"),
    (r"\b(badge|employee|staff)\s*(no|number|id|code)\b|बॅज|बैज|कर्मचारी क्र", "user.badge_no"),
    (r"\bdistrict\b|जिल्हा|जिला", "user.district"),
    (r"\b(block|taluka|tehsil)\b|तालुका|तहसील|ब्लॉक", "user.block"),
    (r"\bphc\b|primary health cent(re|er)|प्राथमिक आरोग्य", "user.phc"),
    (r"\bsub[- ]?cent(re|er)\b|उपकेंद्र|उप केंद्र", "user.sub_centre"),
    (r"\bvillage\b|गाव|गांव|ग्राम", "user.village"),
    (r"\bdate of (the )?(survey|visit|interview|filling|screening|assessment|enrol?ment)\b|सर्वेक्षण.*(दिनांक|तारीख)|"
     r"भेटीची (तारीख|दिनांक)", "today"),
]


def worker_suggestion(label: str) -> str | None:
    """'user.<key>' / 'today' when the label asks for the interviewer's own detail, else None."""
    if _NOT_WORKER.search(label):
        return None
    for pat, src in _WORKER_RULES:
        if re.search(pat, label, re.I):
            return src
    return None


def _suggest_worker(f: dict[str, Any], label: str) -> None:
    f.pop("prefill", None)  # a borrowed lexicon concept's prefill is the CBAC's, not this form's
    src = worker_suggestion(label)
    if not src:
        return
    f["answered_by"], f["worker_suggested"] = "worker", True
    if (src == "today") == (f["type"] == "date") and (src == "today" or f["type"] == "text"):
        f["prefill"] = src  # otherwise typed by the interviewer at the start


def field_type_from_label(label: str) -> tuple[str, str | None]:
    low = label.lower()
    for pat, out in _LABEL_TYPES:
        if re.search(pat, low):
            return ("int", None) if out[0] == "number" and re.search(r"\bage\b|how many|number of|\bno\.? of", low) else out
    return "text", None


def _generated(it: dict[str, Any], sid: str, tr, lex: dict[str, Any], taken: set[str]) -> dict[str, Any]:
    label = clean_label(it["label"])
    fid = f"{sid.lower()}_{slug(label, 28)}"
    if it.get("qno"):  # "q4a_date_of_birth": the form's own question number first
        part = it.get("part") or ""
        fid = f"q{it['qno']}{part if len(part) == 1 else ''}_{slug(part if len(part) > 1 else label, 20)}"
    while fid in taken:
        fid += "_x"
    f: dict[str, Any] = {"id": fid, "generated": True, "label": tr(label)}
    low = label.lower()
    if it["kind"] == "slot":
        prompt = _slot_field(f, it, label, tr, lex)
    elif it["kind"] == "yesno":  # a fillable checkbox may stay unticked: not required
        f.update(type="yesno", required=not it.get("widget"), options=copy.deepcopy(lex["option_sets"]["yes_no"]))
        q = label.rstrip("*").strip()
        prompt = q if q.endswith("?") else (q + "?" if re.match(r"(do|does|are|is|have|has|any)\b", low)
                                            else f"Do you have {q[:1].lower() + q[1:]}?")
    elif it["kind"] == "scored":
        opts = []
        for o in it["options"]:
            txt = o["text"] if isinstance(o["text"], str) else " / ".join(o["text"].values())
            opts.append({"value": slug(txt, 24), "score": o["score"], "label": tr(txt),
                         "synonyms": {"en": [norm(txt)]}})
        f.update(type="choice", required=True, scored=True, options=opts)
        prompt = label if label.endswith("?") else f"{label}?"
    elif it["kind"] == "choice":  # fillable radio group / combo box: the PDF's own options
        f.update(type="choice", required=False,
                 options=[{"value": slug(o["text"], 24), "label": tr(o["text"]), "synonyms": {"en": [norm(o["text"])]}}
                          for o in it["options"]])
        prompt = f"{label}: " + ", ".join(o["text"] for o in it["options"]) + "?"
    elif it["kind"] == "options" and option_ranges(it):  # "2 | 3 | 4+": the answer is a number; fill circles its range
        typ, kind = field_type_from_label(low)
        f.update(type=typ if typ in ("int", "number") else "int", required=False)
        prompt = f"What is the {label[:1].lower() + label[1:]}?"
    elif it["kind"] == "options":  # "Male | Female | Other" printed in cells: one is circled
        f.update(type="choice", required=False,
                 options=[{"value": slug(o["text"], 24), "label": tr(o["text"]), "synonyms": {"en": [norm(o["text"])]}}
                          for o in it["options"]])
        prompt = f"{label}: " + ", ".join(o["text"] for o in it["options"]) + "?"
    elif it["kind"] == "circle":
        opts = [{"value": slug(o["text"], 24), "score": 0, "label": tr(o["text"]),
                 "synonyms": {"en": [norm(o["text"])]}} for o in it["options"]]
        opts.append({"value": "none", "score": 0, "on_pdf": False, "label": tr("None of these"),
                     "synonyms": {"en": ["none", "no", "nothing"], "hi": ["कुछ नहीं", "नहीं"], "mr": ["काही नाही", "नाही"]}})
        f.update(type="multi", required=True, options=opts)
        prompt = f"{label}: " + ", ".join(o["text"] for o in it["options"]) + "?"
    else:
        typ, kind = field_type_from_label(low)
        f.update(type=typ, required=False)
        if kind:
            f["kind"] = kind
        if it.get("codes"):
            f.update(type="yesno", options=copy.deepcopy(lex["option_sets"]["yes_no"]))
            f.pop("kind", None)
        prompt = f"What is the {label[:1].lower() + label[1:]}?"
    f["prompts"] = tr(prompt)
    return f


def _slot_field(f: dict[str, Any], it: dict[str, Any], label: str, tr, lex: dict[str, Any]) -> str:
    """Type, options and spoken question of a box read from a drawn form; returns the English prompt."""
    codes = it.get("codes") or []
    n = len(it["place"].get("rects", [])) or 1
    if it.get("serial"):
        f.update(type="auto", auto="member_index", required=False)
        return label
    if it["answer"] in ("code", "codes") and codes:
        yes_no = {norm(c["text"]) for c in codes} == {"yes", "no"}
        if yes_no and it["answer"] == "code":
            f.update(type="yesno", required=False, options=copy.deepcopy(lex["option_sets"]["yes_no"]))
            for o in f["options"]:
                o["code"] = next(c["code"] for c in codes if norm(c["text"]) == ("yes" if o["value"] == "Y" else "no"))
            q = label.rstrip("?")
            return q + "?" if re.match(r"(is|are|do|does|has|have)\b", q, re.I) else f"{q}: yes or no?"
        opts, seen = [], set()
        for c in codes:
            value = slug(c["text"], 24)
            if value in seen or value == "field":
                value = f"code_{c['code']}"
            seen.add(value)
            opts.append({"value": value, "code": c["code"], "label": tr(c["text"]), "synonyms": {"en": [norm(c["text"])]}})
        f.update(type="choice" if it["answer"] == "code" else "multi", required=False, options=opts)
        if it["answer"] == "codes":
            f["validation"] = {"max_items": n}
        return f"{label}: " + ", ".join(c["text"] for c in codes) + "?"
    if it["answer"] == "date":
        f.update(type="date", required=False)
    elif it["answer"] in ("digits", "code", "codes"):  # boxes for a number, one digit each
        f.update(type="int", required=False, validation={"min": 0, "max": 10 ** n - 1})
    else:
        typ, kind = field_type_from_label(label)
        f.update(type=typ if typ in ("text", "date") else "text", required=False)
        if kind:
            f["kind"] = kind
    return label if label.endswith("?") else f"What is the {label[:1].lower() + label[1:]}?"


_RECT_KEYS = ("rect", "text_rect")
_RECTS_KEYS = ("rects", "lines", "alt_rects")


def _shift(place: dict[str, Any], dy: float) -> dict[str, Any]:
    out = copy.deepcopy(place)
    for k in _RECT_KEYS:
        if out.get(k):
            out[k] = [out[k][0], round(out[k][1] + dy, 2), out[k][2], round(out[k][3] + dy, 2)]
    for k in _RECTS_KEYS:
        if out.get(k):
            out[k] = [[r[0], round(r[1] + dy, 2), r[2], round(r[3] + dy, 2)] for r in out[k]]
    return out


def _slot_layout(it: dict[str, Any], f: dict[str, Any], report: dict[str, Any]) -> dict[str, Any]:
    """The box(es) of row 1 (+ the same on every other person row, and on the pages that repeat the column)."""
    lay = {**copy.deepcopy(it["place"]), "page": it["page"], "drawn": True}
    if f.get("options") and lay["kind"] in ("code", "comb"):
        lay["codes"] = {o["value"]: o["code"] for o in f["options"] if o.get("code") is not None}
        for o in f["options"]:
            if o.get("code") is None:
                o["on_pdf"] = False
                report["warnings"].append(f"{f['id']}: answer '{o['label']['en']}' has no code on the form")
    if not it.get("rows"):
        return lay
    pitch, count = it["rows"]["pitch"], it["rows"]["count"]
    rows = []
    for k in range(count):
        inst = _shift(lay, k * pitch)
        also = [_shift({**a["place"], "page": a["page"], "drawn": True, **({"codes": lay["codes"]} if lay.get("codes") else {})}, k * a["pitch"]) for a in it.get("also", [])]
        if also:
            inst["also"] = also
        rows.append(inst)
    return {"kind": "rows", "rows": rows}


def _code_options(f: dict[str, Any], codes: list[dict[str, str]]) -> None:
    """A lexicon question (Sex: F/M/O) on a form that writes codes (Male 1, Female 2, Other 3): pair them up."""
    opts = f.get("options") or []
    free = list(codes)
    for o in opts:
        names = [o["label"]["en"], *o.get("synonyms", {}).get("en", [])]
        best = max(free, key=lambda c: max(similarity(c["text"], t) for t in names), default=None)
        if best is not None and max(similarity(best["text"], t) for t in names) >= 0.5:
            o["code"] = best["code"]
            o["label"] = {**o["label"], "en": best["text"]}
            free.remove(best)
    left = [o for o in opts if "code" not in o]
    if len(left) == 1 and len(free) == 1:
        left[0]["code"] = free[0]["code"]


def _place(it: dict[str, Any], f: dict[str, Any], report: dict[str, Any]) -> dict[str, Any]:
    """Where this field's answer goes on the PDF, and align the field's options/bands with the PDF's rows."""
    page = it["page"]
    if it["kind"] == "slot":
        if it.get("codes") and f.get("options") and not any("code" in o for o in f["options"]):
            _code_options(f, it["codes"])
        return _slot_layout(it, f, report)
    wid = it.get("widget")
    if wid:  # fillable field: filled by its name; choices map our option value -> the PDF's own on-state / export
        lay = {"kind": "widget", "page": page, "name": wid["name"], "wtype": wid["wtype"], "rect": it["value_rect"]}
        if wid["wtype"] == "checkbox":
            lay["on"] = wid.get("on", "Yes")
        if it.get("options"):
            lay["options"] = {o["value"]: po["on"] for o, po in zip(f.get("options", []), it["options"])}
            lay["option_rects"] = {o["value"]: po["rect"] for o, po in zip(f.get("options", []), it["options"])
                                   if po.get("rect")}
        return lay
    if it["kind"] in ("text", "yesno"):
        lay: dict[str, Any] = {"kind": it["kind"], "page": page, "rect": it["value_rect"]}
        if it.get("codes"):
            lay["codes"] = it["codes"]
        if it.get("inline_options"):  # e.g. which identifier: Aadhar Card / UID / Voter ID
            lay["id_types"] = {}
            for o in it["inline_options"]:
                t = o["text"].lower()
                key = "aadhaar" if "aadh" in t else "voter" if "voter" in t else "uid" if "uid" in t else slug(t, 12)
                lay["id_types"][key] = o["rects"]
        return lay

    if it["kind"] == "options":
        return _options_layout(it, f, report)

    if it["kind"] == "circle":
        lay = {"kind": "circle", "page": page, "options": {}}
        opts = f.setdefault("options", [])
        taken: set[str] = set()
        for po in it["options"]:
            best = max(((max(similarity(po["text"], t) for t in [o["label"]["en"], *o.get("synonyms", {}).get("en", [])]), o)
                        for o in opts if o["value"] not in taken), key=lambda x: x[0], default=(0, None))
            if best[1] is not None and best[0] >= MATCH_MIN:
                o = best[1]
                o["label"] = {**o["label"], "en": po["text"]}
            else:
                o = {"value": slug(po["text"], 24), "score": 0, "label": {lang: po["text"] for lang in LANGS},
                     "synonyms": {"en": [norm(po["text"])]}}
                opts.append(o)
                report["warnings"].append(f"{f['id']}: option '{po['text']}' is new (not in lexicon)")
            taken.add(o["value"])
            o.pop("on_pdf", None)
            lay["options"][o["value"]] = po["rects"]
        for o in opts:  # options the official form does not print (e.g. LPG, none) stay answerable; fill writes them at the end of the line and rings them
            if o["value"] not in taken:
                o["on_pdf"] = False
        return lay

    # scored question
    lay = {"kind": "scored", "page": page, "score_rect": it.get("score_rect"), "rows": []}
    nr = it.get("note_rect")  # free space under the question: where a measured number (waist cm) is noted
    if f["type"] == "number" and nr and nr[3] - nr[1] >= 9:
        lay["note_rect"] = nr
    if f["type"] == "derived":  # e.g. A1 age bands, scored from the personal Age answer
        bands = []
        for o in it["options"]:
            b = parse_band(o["text"]) or {}
            bands.append({"min": b.get("min", 0), "max": b.get("max", 999), "score": o["score"], "label": o["text"]})
            lay["rows"].append({"key": len(bands) - 1, "score": o["score"], "oval": o["digit_rect"]})
        if bands and bands[0]["min"] > 0:  # under the first band (e.g. < 30): outside the target group, score 0
            bands.insert(0, {"min": 0, "max": bands[0]["min"] - 1, "score": 0, "label": f"<{bands[0]['min']}",
                             "on_pdf": False})
            for r in lay["rows"]:
                r["key"] += 1
        f["bands"] = bands
        return lay
    if f["type"] == "number" and it.get("sub_columns"):  # e.g. waist bands that differ for Female / Male
        by_sex: dict[str, list] = {}
        for col in it["sub_columns"]:
            code = "F" if col.lower().startswith(("fem", "wom")) else "M" if col.lower().startswith(("male", "men")) else col
            by_sex[code] = []
            for o in it["options"]:
                b = parse_band(o["text"][col]) or {}
                by_sex[code].append({"max": b.get("max", 999), "score": o["score"], "label": o["text"][col]})
        if "M" in by_sex:
            by_sex.setdefault("O", copy.deepcopy(by_sex["M"]))
        f["bands_by_sex"] = by_sex
        lay["rows"] = [{"key": k, "score": o["score"], "oval": o["digit_rect"]} for k, o in enumerate(it["options"])]
        return lay
    # choice / yes-no with a score per option: align options with the PDF rows, scores from the PDF
    opts = f.get("options", [])
    taken: set[str] = set()
    for o_pdf in it["options"]:
        txt = o_pdf["text"] if isinstance(o_pdf["text"], str) else " ".join(o_pdf["text"].values())
        best = max(((max(similarity(txt, t) for t in [o["label"]["en"], *o.get("synonyms", {}).get("en", [])]), o)
                    for o in opts if o["value"] not in taken), key=lambda x: x[0], default=(0, None))
        if best[1] is None or best[0] < 0.34:
            report["warnings"].append(f"{f['id']}: PDF option '{txt}' not matched to an answer value")
            continue
        o = best[1]
        taken.add(o["value"])
        o["score"] = o_pdf["score"]
        o["label"] = {**o["label"], "en": txt}
        lay["rows"].append({"key": o["value"], "score": o_pdf["score"], "oval": o_pdf["digit_rect"]})
    f["scored"] = True
    return lay


def _options_layout(it: dict[str, Any], f: dict[str, Any], report: dict[str, Any]) -> dict[str, Any]:
    """Option cells printed beside a question: what to circle for each answer. A number circles the range it falls
    in ("4+" for 5); a choice circles its own word (options matched to a borrowed concept by wording)."""
    cells = [o["cell"] for o in it["options"]]
    lay: dict[str, Any] = {"kind": "options", "page": it["page"],
                           "area": [cells[0][0], cells[0][1], cells[-1][2], cells[-1][3]]}
    ranges = option_ranges(it) if f["type"] in ("int", "number") else None
    if ranges:
        lay["ranges"] = [{**r, "rects": o["rects"]} for r, o in zip(ranges, it["options"])]
        return lay
    opts = f.setdefault("options", [])
    lay["options"] = {}
    taken: set[str] = set()
    for po in it["options"]:
        best = max(((max(similarity(po["text"], t) for t in [o["label"]["en"], *o.get("synonyms", {}).get("en", [])]), o)
                    for o in opts if o["value"] not in taken), key=lambda x: x[0], default=(0, None))
        if best[1] is None or best[0] < MATCH_MIN:
            report["warnings"].append(f"{f['id']}: PDF option '{po['text']}' not matched to an answer value")
            continue
        taken.add(best[1]["value"])
        lay["options"][best[1]["value"]] = po["rects"]
    return lay
