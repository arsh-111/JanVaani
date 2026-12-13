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
from ..forms import bands_of, fields, load_form, load_layout, template_path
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
        self.shapes: dict[int, Any] = {}  # page number -> one Shape for all plain text, committed once

    def shape(self, page: pymupdf.Page) -> Any:
        if page.number not in self.shapes:
            self.shapes[page.number] = page.new_shape()
        return self.shapes[page.number]

    def commit(self) -> None:
        for sh in self.shapes.values():
            sh.commit()
        self.shapes.clear()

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


def free_after_options(page: pymupdf.Page, lay: dict[str, Any]) -> pymupdf.Rect | None:
    """Blank space on the line of the last printed option, after the last printed word (or `extra_rect` in the layout)."""
    if lay.get("extra_rect"):
        return pymupdf.Rect(lay["extra_rect"])
    rects = [pymupdf.Rect(r) for rs in lay["options"].values() for r in rs]
    if not rects:
        return None
    last = max(rects, key=lambda r: (r.y0, r.x1))
    cy = (last.y0 + last.y1) / 2
    words = [w for w in page.get_text("words") if w[1] < cy < w[3]]
    x_end = max([w[2] for w in words] + [last.x1])
    area = pymupdf.Rect(x_end + 8, last.y0, page.rect.width - 24, last.y1)
    return area if area.width >= 24 else None


def write_and_ring(page: pymupdf.Page, w: "_Writer", lay: dict[str, Any], text: str) -> None:
    """Mark an answer the paper does not print, as a person would by hand: write it and draw a ring around it."""
    area = free_after_options(page, lay)
    if area is None:
        return
    size = 9.5
    width = pymupdf.get_text_length(text, fontname="helv", fontsize=size) * 1.15 + 8  # Noto Sans runs wider
    if width > area.width - 24:
        size = max(6.5, size * (area.width - 24) / width)
        width = pymupdf.get_text_length(text, fontname="helv", fontsize=size) * 1.15 + 8
    r = pymupdf.Rect(area.x0 + 12, area.y0, min(area.x0 + 12 + width, area.x1 - 10), area.y1)
    w.text(page, r, text, size=size)
    ink = [wd for wd in page.get_text("words", clip=r) if wd[0] >= r.x0 - 1]
    if ink:  # ring what was actually written, padded so the ellipse clears the first and last letters
        r = pymupdf.Rect(min(x[0] for x in ink) - 3, r.y0, max(x[2] for x in ink) + 3, r.y1)
    ring_words(page, r, max_extra=min(12, 0.18 * r.width + 3))


def _label(f: dict[str, Any], value: Any) -> str:
    return next((o["label"]["en"] for o in f.get("options", []) if o["value"] == value), str(value))


def display(f: dict[str, Any], value: Any) -> str:
    if value is None or value == "" or value == []:
        return ""
    if (f.get("sensitive") or f["type"] == "identifier") and isinstance(value, str) and len(value) > 4:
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
    elif f.get("bands_by"):  # bands chosen by another answer (e.g. waist bands by sex)
        bands = bands_of(f, answers)
        key = _band_index(bands, answers.get(f["id"])) if bands else None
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
    per_sheet = doc.page_count
    _add_sheets(doc, layout, answers)
    for f in fields():
        lay = layout.get(f["id"])
        if not lay:
            continue
        value = answers.get(f["id"])
        kind = lay["kind"]
        if lay.get("drawn"):  # boxes of a form drawn without a text layer (roster.py)
            for place in [lay, *lay.get("also", [])]:  # a column the form repeats on a later page
                pg = place.get("page", lay["page"]) + per_sheet * place.get("sheet", lay.get("sheet", 0))
                if pg < doc.page_count:
                    _write_box(doc[pg], {**place, "kind": place.get("kind", kind)}, f, value, w)
            continue
        page = doc[lay["page"] + per_sheet * lay.get("sheet", 0)]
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
        elif kind == "widget":
            _fill_widget(page, lay, f, value, w)
        elif kind == "yesno":
            if value in ("Y", "N"):
                w.text(page, lay["rect"], _label(f, value), size=9.5, align="center", bold=value == "Y")
        elif kind == "circle":
            unprinted = []
            for v in value if isinstance(value, list) else [value] if value not in (None, "") else []:
                rects = lay["options"].get(v)
                if rects:
                    for r in rects:
                        ring_words(page, r)
                else:  # e.g. LPG / none: not printed on the form -> written at the end of the line and ringed
                    unprinted.append(_label(f, v))
            if unprinted:
                write_and_ring(page, w, lay, ", ".join(unprinted))
        elif kind == "options":
            _fill_options(page, lay, f, value, w)
        elif kind == "scored":
            if f["type"] == "number" and value is not None and lay.get("note_rect"):
                unit = f" {f['unit']}" if f.get("unit") else ""
                w.text(page, lay["note_rect"], f"{display(f, value)}{unit}", size=9, align="center")
            row = _row_for(f, lay, answers)
            if row:
                oval(page, row["oval"])
                if lay.get("score_rect"):
                    w.text(page, lay["score_rect"], str(row["score"]), size=11, align="center", bold=True)
    w.commit()
    tot = layout.get("_total")
    if tot and any(v is not None for v in result["items"].values()):
        w.text(doc[tot["page"]], tot["rect"], str(result["total"]), size=11, align="center", bold=True)
    _added_page(doc, answers, w)
    _footer(doc, meta, w)
    return finish(doc)


def _fill_options(page: pymupdf.Page, lay: dict[str, Any], f: dict[str, Any], value: Any, w: _Writer) -> None:
    """Option cells beside a question: circle the printed option (a number: the range it falls in, 5 -> "4+").
    An answer no printed option covers is written in the row's free space and ringed, as a person would."""
    if value in (None, "", []):
        return
    if lay.get("ranges"):
        try:
            num = float(value)
        except (TypeError, ValueError):
            num = None
        rects = next((r["rects"] for r in lay["ranges"] if num is not None and r["min"] <= num <= r["max"]), None)
    else:
        rects = lay.get("options", {}).get(value)
    if rects:
        for r in rects:
            ring_words(page, r)
        return
    area = pymupdf.Rect(lay["area"])
    ink = [wd for wd in page.get_text("words", clip=area)]
    x0 = max([wd[2] for wd in ink] + [area.x0]) + 8
    if area.x1 - 4 - x0 >= 16:
        r = pymupdf.Rect(x0, area.y0, area.x1 - 4, area.y1)
        w.text(page, r, display(f, value), size=9.5)
        ring_words(page, pymupdf.Rect(x0 - 3, r.y0 + r.height * 0.25, min(r.x1, x0 + 40), r.y1 - r.height * 0.25))


def _added_page(doc: pymupdf.Document, answers: dict[str, Any], w: _Writer) -> None:
    """Questions the supervisor added without marking a place on the PDF (the paper does not print them) get a
    page of their own at the end, as label + answer lines (identifiers masked, like everywhere else)."""
    layout = load_layout()
    added = [f for f in fields() if f.get("added") and f["id"] not in layout]
    if not added:
        return
    size = doc[0].rect
    page = doc.new_page(width=size.width, height=size.height)
    x0, x1, y = 42, size.width - 42, 48
    title = load_form().get("title", {})
    w.text(page, (x0, y, x1, y + 22), "Additional questions", size=13, bold=True)
    w.text(page, (x0, y + 20, x1, y + 36), title.get("en", ""), size=8)
    y += 50
    for f in added:
        if y > size.height - 70:
            page = doc.new_page(width=size.width, height=size.height)
            y = 48
        label = f["label"].get("en", f["id"])
        w.text(page, (x0, y, x1, y + 16), label, size=9.5, bold=True)
        w.text(page, (x0 + 10, y + 16, x1, y + 32), display(f, answers.get(f["id"])) or " ", size=10)
        page.draw_line((x0 + 10, y + 33), (x1, y + 33), color=(0.6, 0.6, 0.6), width=0.5)
        y += 44


def _add_sheets(doc: pymupdf.Document, layout: dict[str, Any], answers: dict[str, Any]) -> None:
    """More people than the form has rows: extra copies of the form, as a worker would take a second sheet."""
    sheets = max([lay.get("sheet", 0) for fid, lay in layout.items()
                  if isinstance(lay, dict) and answers.get(fid) not in (None, "", [])] + [0])
    if sheets:
        src = pymupdf.open(template_path())
        for _ in range(sheets):
            doc.insert_pdf(src)


def _codes(f: dict[str, Any], lay: dict[str, Any], value: Any) -> list[str]:
    vals = value if isinstance(value, list) else [value]
    return [str((lay.get("codes") or {}).get(v, next((o.get("code") for o in f.get("options", []) if o["value"] == v), v)))
            for v in vals]


def _plain(page: pymupdf.Page, rect, text: str, size: float, w: _Writer, align: str = "left") -> None:
    """ASCII in a box of a drawn page. Every separate insert re-parses the page's (huge) content stream, so all of
    a page's plain text goes into one Shape, committed once in render_record."""
    if not text.isascii():
        w.text(page, rect, text, size=size, align=align)
        return
    r = pymupdf.Rect(rect)
    size = min(size, r.height * 0.8)
    width = pymupdf.get_text_length(text, fontname="helv", fontsize=size)
    if width > r.width - 2:
        size = max(4.5, size * (r.width - 2) / width)
        width = pymupdf.get_text_length(text, fontname="helv", fontsize=size)
    x = r.x0 + (r.width - width) / 2 if align == "center" else r.x0 + 1
    w.shape(page).insert_text((x, r.y0 + (r.height + size * 0.7) / 2), text, fontname="helv", fontsize=size, color=INK)


def _write_box(page: pymupdf.Page, lay: dict[str, Any], f: dict[str, Any], value: Any, w: _Writer) -> None:
    """Drawn-form answer boxes: one digit per box (comb), a code box (+ its name), or several ruled lines."""
    if value in (None, "", []):
        return
    kind = lay["kind"]
    if kind == "comb":
        rects = lay["rects"]
        if lay.get("date") or f["type"] == "date":
            try:
                chars = list(date.fromisoformat(str(value)).strftime("%d%m%Y"))
            except ValueError:
                return
        elif f.get("options"):  # codes, one per box ("1", "12" -> two boxes)
            chars = list("".join(_codes(f, lay, value)))
        else:
            chars = list(display(f, value))
        chars = chars[-len(rects):]
        if not (lay.get("date") or f["type"] == "date"):  # numbers sit right-aligned, as written by hand
            rects = rects[len(rects) - len(chars):]
        for r, ch in zip(rects, chars):
            _plain(page, r, ch, 10, w, "center")
    elif kind == "code":
        if f.get("options"):
            _plain(page, lay["rect"], ",".join(_codes(f, lay, value)), 10, w, "center")
            if lay.get("text_rect"):
                _plain(page, lay["text_rect"], display(f, value), 8, w)
        else:
            _plain(page, lay["rect"], display(f, value), 10, w, "center")
    else:  # text over ruled lines: comma-separated parts on successive lines
        text = display(f, value)
        lines = lay.get("lines") or [lay["rect"]]
        parts = [p.strip() for p in text.split(",")] if len(lines) > 1 else [text]
        if len(parts) > len(lines):
            parts = parts[:len(lines) - 1] + [", ".join(parts[len(lines) - 1:])]
        for r, t in zip(lines, parts):
            _plain(page, r, t, 8.5, w)


def _fill_widget(page: pymupdf.Page, lay: dict[str, Any], f: dict[str, Any], value: Any, w: _Writer) -> None:
    """Fillable PDF: set the form's own field by name, so the result is still a real filled form.
    Text the standard PDF form fonts cannot show (Devanagari) is drawn on the page in the field's box instead."""
    if value in (None, "", []):
        return
    for wd in page.widgets() or []:
        if wd.field_name != lay["name"]:
            continue
        if lay["wtype"] == "text":
            text = display(f, value)
            if text.isascii():
                wd.field_value = text
                wd.update()
            else:
                w.text(page, lay["rect"], text)
        elif lay["wtype"] == "checkbox":
            wd.field_value = value == "Y"
            wd.update()
        elif lay["wtype"] == "radio":  # the chosen button by its position (on-state names are often missing)
            r = lay.get("option_rects", {}).get(value)
            wd.field_value = bool(r) and all(abs(a - b) < 0.6 for a, b in zip(wd.rect, r))
            wd.update()
        elif lay["wtype"] == "choice" and value in lay.get("options", {}):
            wd.field_value = lay["options"][value]
            wd.update()


def finish(doc: pymupdf.Document) -> bytes:
    """Every text box embeds its font: keep only the glyphs used and merge duplicates (MBs -> ~template size)."""
    doc.subset_fonts()
    return doc.tobytes(garbage=4, deflate=True, use_objstms=1)


def _footer(doc: pymupdf.Document, meta: dict[str, Any], w: _Writer) -> None:
    if not meta:
        return
    pages = load_form().get("source", {}).get("form_pages") or [doc.page_count - 1]
    page = doc[pages[-1]]
    parts = ["Filled with JanVaani (voice-assisted, reviewed by the user)"]
    if meta.get("record_id"):
        parts.append(f"Record {meta['record_id']}")
    if meta.get("confirmed_by"):
        parts.append(f"Confirmed by: {meta['confirmed_by']}")
    if meta.get("submitted_at"):
        parts.append(meta["submitted_at"])
    if load_form().get("scoring", {}).get("enabled"):  # screening forms with scores / referral actions
        parts.append("Screening checklist only, not a diagnosis")
    r = page.rect
    page.insert_text((24, r.height - 14), "  ·  ".join(parts), fontsize=6.5, color=(0.45, 0.45, 0.45))


def sample_answers() -> dict[str, Any]:
    """Synthetic record (no real person) used by `python -m app.pdfform sample` and the calibration preview."""
    ans: dict[str, Any] = {
        "asha_name": "Sunita Pawar", "village": "Shivapur", "mpw_anm_name": "Rekha Jadhav", "sub_centre": "Shivapur SC",
        "phc": "Wadgaon PHC", "date": date.today().isoformat(), "name": "रमेश पाटील", "identifier": "234567890124",
        "age": 52, "sex": "F", "health_insurance_scheme": "Y", "telephone": "9876543210",
        "address": "घर क्र. 12, शिवापूर, ता. हवेली, जि. पुणे", "a2_tobacco": "daily", "a3_alcohol": "N", "a4_waist": 92,
        "a5_activity": "lt150", "a6_family_history": "Y", "c_cooking_fuel": ["firewood", "cow_dung"],
        "c_occupational": ["crop_burning", "industry"],
    }
    by_id = load_form()["by_id"]
    for f in fields():
        if f["type"] == "yesno" and f["id"] not in ans:
            ans[f["id"]] = "Y" if f["id"] in ("b1_cough_2wk", "b1_night_sweats", "b2_breast_lump") else "N"
    ans = {k: v for k, v in ans.items() if k in by_id}
    for f in fields():  # any other form: a plausible synthetic value per type
        if f["id"] not in ans and f["type"] not in ("derived", "auto"):
            v = date.today().isoformat() if f["type"] == "date" else _SAMPLE.get(f.get("kind") or f["type"])
            opts = [o["value"] for o in f.get("options", []) if o.get("on_pdf", True)]
            if f["type"] in ("choice", "yesno") and opts:
                v = opts[0]
            elif f["type"] == "multi" and opts:
                v = opts[:1]
            elif f["type"] in ("int", "number"):
                v = f.get("validation", {}).get("min") or 35
                if f.get("validation", {}).get("max") is not None:
                    v = min(v, f["validation"]["max"])
            if v is not None:
                ans[f["id"]] = v
    for g in load_form().get("groups") or []:  # two people on a household schedule; serials are written by code
        if g.get("count_field") in by_id:
            ans[g["count_field"]] = 2
    for f in fields():
        if f["type"] == "auto" and f.get("auto") == "member_index" and f.get("member"):
            ans[f["id"]] = f["member"]
    return ans


_SAMPLE = {"person_name": "Sample Person", "place": "Shivapur", "facility": "Shivapur PHC", "address": "House 12, Shivapur",
           "text": "Sample", "phone": "9876543210", "pincode": "411001",
           "email": "sample@example.org", "identifier": "234567890124", "abha_number": "91-2345-6789-0123",
           "abha_address": "sample.person@sbx", "lgd_code": "563211", "hfr_id": "IN2710000123"}
