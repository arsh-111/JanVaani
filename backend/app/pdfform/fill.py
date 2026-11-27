"""Fill the *official* PDF (not a recreation) with PyMuPDF, at the coordinates read from that same PDF.

Text goes into the measured free area of each cell (vertically centred, shrunk to fit; Devanagari is shaped by
PyMuPDF's HTML engine with Noto fonts). Choices are marked the way the paper form asks: the score digit in
"Circle Any" gets an oval, Part C options get ovals around the printed words, Yes/No cells get "Yes"/"No",
"Write Score" and "Total Score" get the numbers. The source PDF is never modified; a new document is returned.
"""
from __future__ import annotations

import html
import re
from datetime import date
from typing import Any

import pymupdf

from ..config import APP_DIR
from ..forms import fields, load_form, load_layout, template_path
from ..scoring import compute

INK = (0.05, 0.16, 0.55)  # blue-black "pen"
FONT_DIR = APP_DIR / "fonts"
CSS = """
@font-face {font-family: JwSans; src: url(NotoSans-Regular.ttf);}
@font-face {font-family: JwDeva; src: url(NotoSansDevanagari-Regular.ttf);}
@font-face {font-family: JwSansB; src: url(NotoSans-Bold.ttf);}
* {font-family: JwSans; color: #0d2a8c; margin: 0; padding: 0; line-height: 1.15;}
.b {font-family: JwSansB;}
.d {font-family: JwDeva;}
"""
_DEV = "ऀ-ॿ‌‍"
_DEVA = re.compile(rf"[{_DEV}]+(?:[\s.,\-/()0-9]*[{_DEV}]+)*")  # a Devanagari run (may contain spaces, digits)
_RUNS = re.compile(_DEVA.pattern + rf"|[^{_DEV}]+")  # Devanagari runs get Noto Sans Devanagari, the rest Noto Sans


class _Writer:
    def __init__(self) -> None:
        self.arch = pymupdf.Archive(str(FONT_DIR))
        self.scratch = pymupdf.open()

    def text(self, page: pymupdf.Page, rect, text: str, size: float = 9, align: str = "left",
             bold: bool = False) -> None:
        if not text:
            return
        r = pymupdf.Rect(rect)
        runs = "".join(f'<span class="d">{html.escape(m)}</span>' if _DEVA.fullmatch(m) else html.escape(m)
                       for m in _RUNS.findall(text))
        cls = "b" if bold else ""
        body = f'<div class="{cls}" style="font-size:{size}pt;text-align:{align}">{runs}</div>'
        sp = self.scratch.new_page(width=page.rect.width, height=page.rect.height)
        spare, _ = sp.insert_htmlbox(r, body, css=CSS, archive=self.arch, scale_low=0.3)
        self.scratch.delete_page(-1)
        if spare > 0:  # centre vertically, then sit ~1pt lower to share the printed labels' baseline
            r.y0 += spare / 2 + min(1.2, spare / 2)
        page.insert_htmlbox(r, body, css=CSS, archive=self.arch, scale_low=0.3 if spare >= 0 else 0)


def oval(page: pymupdf.Page, rect, pad_x: float = 4.5, pad_y: float = 0.0, width: float = 1.1) -> None:
    """Circle a printed digit: the glyph box widened by pad_x (a near-circle around a single figure)."""
    r = pymupdf.Rect(rect)
    page.draw_oval(pymupdf.Rect(r.x0 - pad_x, r.y0 - pad_y, r.x1 + pad_x, r.y1 + pad_y), color=INK, width=width)


def ring_words(page: pymupdf.Page, rect, width: float = 1.0, max_extra: float = 5.5) -> None:
    """Circle printed words without cutting through them: an ellipse that encloses the ink (cap height, not the
    full line box) while staying inside the row height. Its half-width is chosen so the ink corners lie inside."""
    r = pymupdf.Rect(rect)
    h = r.height
    cy = r.y0 + 0.56 * h  # ink sits below the middle of the line box (ascender space on top)
    b = 0.5 * h - 0.2  # half-height: as tall as the line box allows
    ink = 0.34 * h  # half of the cap/x-height ink
    hw = r.width / 2
    a = hw / max(0.35, (1 - (ink / b) ** 2) ** 0.5)
    a = min(a, hw + max_extra)
    cx = (r.x0 + r.x1) / 2
    page.draw_oval(pymupdf.Rect(cx - a, cy - b, cx + a, cy + b), color=INK, width=width)


def _label(f: dict[str, Any], value: Any) -> str:
    return next((o["label"]["en"] for o in f.get("options", []) if o["value"] == value), str(value))


def display(f: dict[str, Any], value: Any) -> str:
    if value is None or value == "" or value == []:
        return ""
    if f.get("sensitive") and isinstance(value, str) and len(value) > 4:
        return "XXXX " + value[-4:]  # identifiers are masked on paper too
    if f["type"] == "date":
        try:
            return date.fromisoformat(str(value)).strftime("%d/%m/%Y")
        except ValueError:
            return str(value)
    if f["type"] in ("choice", "yesno"):
        return _label(f, value)
    if f["type"] == "multi":
        return ", ".join(_label(f, v) for v in value)
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value)


def _id_type(value: str) -> str:
    v = re.sub(r"[\s-]", "", str(value)).upper()
    if v.isdigit() and len(v) == 12:
        return "aadhaar"
    if re.fullmatch(r"[A-Z]{3}\d{7}", v):
        return "voter"
    return "uid"


def _band_index(bands: list[dict[str, Any]], value: Any) -> int | None:
    if not isinstance(value, (int, float)):
        return None
    for i, b in enumerate(bands):
        if b.get("min", float("-inf")) <= value <= b.get("max", float("inf")):
            return i
    return None


def _row_for(f: dict[str, Any], lay: dict[str, Any], answers: dict[str, Any]) -> dict[str, Any] | None:
    if f["type"] == "derived":
        key = _band_index(f.get("bands", []), answers.get(f.get("derived_from", "")))
    elif f.get("bands_by_sex"):
        sex = answers.get("sex")
        bands = f["bands_by_sex"].get(sex) if sex else None
        key = next((i for i, b in enumerate(bands or []) if isinstance(answers.get(f["id"]), (int, float))
                    and answers[f["id"]] <= b["max"]), None)
    else:
        key = answers.get(f["id"])
    return next((r for r in lay.get("rows", []) if r["key"] == key), None) if key is not None else None


def render_record(answers: dict[str, Any], meta: dict[str, Any] | None = None, lang: str = "en") -> bytes:
    """Official PDF with the answers written/circled in place. `lang` is unused: the official form is English;
    free-text answers are printed as spoken (Devanagari supported)."""
    meta = meta or {}
    layout = load_layout()
    doc = pymupdf.open(template_path())
    w = _Writer()
    result = compute(answers)
    for f in fields():
        lay = layout.get(f["id"])
        if not lay:
            continue
        page = doc[lay["page"]]
        value = answers.get(f["id"])
        kind = lay["kind"]
        if kind == "text":
            if value in (None, "", []):
                continue
            if lay.get("codes"):  # "(Y/N) ____" -> write the code
                lab = _label(f, value)
                code = next((c for c in lay["codes"] if c.lower() in (str(value).lower(), lab[:1].lower())), lab)
                w.text(page, lay["rect"], code, size=10, align="center")
                continue
            if lay.get("id_types"):  # circle which identifier it is
                for r in lay["id_types"].get(_id_type(value), []):
                    ring_words(page, r, width=0.9, max_extra=3)
            w.text(page, lay["rect"], display(f, value))
        elif kind == "yesno":
            if value in ("Y", "N"):
                w.text(page, lay["rect"], _label(f, value), size=9.5, align="center", bold=value == "Y")
        elif kind == "circle":
            for v in value or []:
                for r in lay["options"].get(v, []):
                    ring_words(page, r)
        elif kind == "scored":
            if f["type"] == "number" and value is not None and lay.get("note_rect"):
                unit = f" {f['unit']}" if f.get("unit") else ""
                w.text(page, lay["note_rect"], f"{display(f, value)}{unit}", size=9, align="center")
            row = _row_for(f, lay, answers)
            if row:
                oval(page, row["oval"])
                if lay.get("score_rect"):
                    w.text(page, lay["score_rect"], str(row["score"]), size=11, align="center", bold=True)
    tot = layout.get("_total")
    if tot and any(v is not None for v in result["items"].values()):
        w.text(doc[tot["page"]], tot["rect"], str(result["total"]), size=11, align="center", bold=True)
    _footer(doc, meta, w)
    return finish(doc)


def finish(doc: pymupdf.Document) -> bytes:
    """Every text box embeds its font: keep only the glyphs used and merge duplicates (MBs -> ~template size)."""
    doc.subset_fonts()
    return doc.tobytes(garbage=4, deflate=True, use_objstms=1)


def _footer(doc: pymupdf.Document, meta: dict[str, Any], w: _Writer) -> None:
    if not meta:
        return
    pages = load_form().get("source", {}).get("form_pages") or [doc.page_count - 1]
    page = doc[pages[-1]]
    parts = ["Filled with Janwani (voice-assisted, reviewed by the ASHA)"]
    if meta.get("record_id"):
        parts.append(f"Record {meta['record_id']}")
    if meta.get("confirmed_by"):
        parts.append(f"Confirmed by: {meta['confirmed_by']}")
    if meta.get("submitted_at"):
        parts.append(meta["submitted_at"])
    parts.append("Screening checklist only, not a diagnosis")
    r = page.rect
    page.insert_text((24, r.height - 14), "  ·  ".join(parts), fontsize=6.5, color=(0.45, 0.45, 0.45))


def sample_answers() -> dict[str, Any]:
    """Synthetic record (no real person) used by `python -m app.pdfform sample` and the calibration preview."""
    ans: dict[str, Any] = {
        "asha_name": "Sunita Pawar", "village": "Shivapur", "mpw_anm_name": "Rekha Jadhav", "sub_centre": "Shivapur SC",
        "phc": "Wadgaon PHC", "date": date.today().isoformat(), "name": "रमेश पाटील", "identifier": "123456789012",
        "age": 52, "sex": "F", "health_insurance_scheme": "Y", "telephone": "9876543210",
        "address": "घर क्र. 12, शिवापूर, ता. हवेली, जि. पुणे", "a2_tobacco": "daily", "a3_alcohol": "N", "a4_waist": 92,
        "a5_activity": "lt150", "a6_family_history": "Y", "c_cooking_fuel": ["firewood", "cow_dung"],
        "c_occupational": ["crop_burning", "industry"],
    }
    by_id = load_form()["by_id"]
    for f in fields():
        if f["type"] == "yesno" and f["id"] not in ans:
            ans[f["id"]] = "Y" if f["id"] in ("b1_cough_2wk", "b1_night_sweats", "b2_breast_lump") else "N"
    return {k: v for k, v in ans.items() if k in by_id}
