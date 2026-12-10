"""The supervisor's view of a form PDF: page images, where each question's answer goes, and what the reader may have
missed. A box drawn by the supervisor becomes an ordinary layout entry (text / yesno / circle), so filling (fill.py)
treats it exactly like a place the reader found.

Coordinates are PDF points (origin top left), the same as layout.json. Not in v1: per-person rows of household
tables (their places repeat per row and per sheet) and the fixed places of fillable widgets and scored rows.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Iterator

import pymupdf

from .store import FormPdfError

MOVABLE = {"text", "yesno", "circle"}
MIN_SIDE = 3.0  # points: smaller than this is a slip of the finger, not a box


def _doc(d: Path) -> pymupdf.Document:
    p = d / "template.pdf"
    if not p.exists():
        raise FormPdfError("This form version has no PDF.")
    return pymupdf.open(p)


def _load(d: Path, name: str) -> Any:
    p = d / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def _rects(v: Any) -> Iterator[list[float]]:
    """Every [x0, y0, x1, y1] inside a layout / analysis entry, however deeply nested."""
    if isinstance(v, list) and len(v) == 4 and all(isinstance(x, (int, float)) for x in v):
        yield [float(x) for x in v]
    elif isinstance(v, dict):
        for x in v.values():
            yield from _rects(x)
    elif isinstance(v, list):
        for x in v:
            yield from _rects(x)


def pages(d: Path) -> list[dict[str, Any]]:
    with _doc(d) as doc:
        return [{"index": p.number, "width": round(p.rect.width, 2), "height": round(p.rect.height, 2),
                 "text_layer": len(p.get_text("text").strip()) >= 20} for p in doc]


def page_png(d: Path, page: int, dpi: int | None = None) -> bytes:
    dpi = max(60, min(int(dpi or os.environ.get("FORM_PAGE_DPI", "110")), 200))  # 200 dpi A4 ~ 7 MB of pixels
    with _doc(d) as doc:
        if not 0 <= page < doc.page_count:
            raise FormPdfError("No such page.")
        return doc[page].get_pixmap(dpi=dpi).tobytes("png")


def _box(fid: str, f: dict[str, Any] | None, lay: dict[str, Any]) -> dict[str, Any] | None:
    page = lay.get("page")
    if not isinstance(page, int):
        return None
    kind = lay.get("kind", "text")
    movable = kind in MOVABLE and not lay.get("drawn") and not (f or {}).get("group") and "sheet" not in lay
    out: dict[str, Any] = {"field_id": fid, "page": page, "kind": kind, "movable": movable,
                           "label": ((f or {}).get("label") or {}).get("en", fid), "added": bool((f or {}).get("added")),
                           "label_rect": lay.get("label_rect")}
    if kind == "circle":
        out["options"] = {v: rs[0] for v, rs in (lay.get("options") or {}).items() if rs}
        out["rect"] = _union(list(out["options"].values()))
    else:
        out["rect"] = lay.get("rect") or _union(list(_rects(lay)))
    return out if out["rect"] else None


def _union(rects: list[list[float]]) -> list[float] | None:
    if not rects:
        return None
    return [min(r[0] for r in rects), min(r[1] for r in rects), max(r[2] for r in rects), max(r[3] for r in rects)]


def boxes(d: Path) -> list[dict[str, Any]]:
    form, layout = _load(d, "form.json"), _load(d, "layout.json")
    by_id = {f["id"]: f for f in form.get("fields", [])}
    out = []
    for fid, lay in layout.items():
        if fid.startswith("_") or not isinstance(lay, dict) or (by_id.get(fid) or {}).get("excluded"):
            continue
        b = _box(fid, by_id.get(fid), lay)
        if b:
            out.append(b)
    return out


def _skip_line(text: str, titles: list[str]) -> bool:
    letters = re.sub(r"[^A-Za-zऀ-ॿ]", "", text)
    if len(letters) < 3:
        return True  # numbers, ticks, stray marks
    low = text.strip().casefold()
    return any(low == t or (len(low) > 8 and low in t) for t in titles)


def missed(d: Path, max_per_page: int = 40) -> list[dict[str, Any]]:
    """Printed lines on the form's pages that no question covers: neither its label nor its answer place. Lines are
    grouped into blocks. A heuristic: instructions and footnotes show up too, which is why they are only *possibly*
    missed. Pages without a text layer (scanned, or drawn as outlines) are not checked."""
    form, layout, analysis = _load(d, "form.json"), _load(d, "layout.json"), _load(d, "analysis.json")
    covered: dict[int, list[pymupdf.Rect]] = {}
    for it in analysis.get("items", []):
        covered.setdefault(it.get("page", -1), []).extend(pymupdf.Rect(r) for r in _rects(it))
    for lay in layout.values():
        if isinstance(lay, dict) and isinstance(lay.get("page"), int):
            covered.setdefault(lay["page"], []).extend(pymupdf.Rect(r) for r in _rects(lay))
    titles = [str((form.get("title") or {}).get("en", "")).casefold()]
    titles += [str((s.get("title") or {}).get("en", "")).casefold() for s in form.get("sections", [])]
    titles += [str(s.get("title", "")).casefold() for s in analysis.get("sections", []) if isinstance(s, dict)]
    titles = [t for t in titles if t]
    pages_with_questions = set(covered)
    out: list[dict[str, Any]] = []
    with _doc(d) as doc:
        for page in doc:
            if page.number not in pages_with_questions:
                continue  # a covering letter or instructions page
            cov = [r + (-2, -2, 2, 2) for r in covered.get(page.number, [])]
            lines = []
            for b in page.get_text("dict")["blocks"]:
                for ln in b.get("lines", []):
                    text = " ".join(s["text"] for s in ln["spans"]).strip()
                    r = pymupdf.Rect(ln["bbox"])
                    if text and not _skip_line(text, titles) and not any(r.intersects(c) for c in cov):
                        lines.append((r, text))
            lines.sort(key=lambda x: (x[0].y0, x[0].x0))
            blocks: list[tuple[pymupdf.Rect, list[str]]] = []
            for r, text in lines:
                last = blocks[-1] if blocks else None
                if last and r.y0 - last[0].y1 < 0.6 * r.height and r.x0 < last[0].x1 and r.x1 > last[0].x0:
                    blocks[-1] = (last[0] | r, last[1] + [text])
                else:
                    blocks.append((pymupdf.Rect(r), [text]))
            for r, texts in blocks[:max_per_page]:
                out.append({"page": page.number, "rect": [round(x, 2) for x in r], "text": " ".join(texts)[:160]})
    return out


def _rect(v: Any, page: pymupdf.Rect, what: str) -> list[float]:
    if not (isinstance(v, (list, tuple)) and len(v) == 4 and all(isinstance(x, (int, float)) for x in v)):
        raise FormPdfError(f"{what} must be [x0, y0, x1, y1] in PDF points.")
    x0, y0, x1, y1 = (float(x) for x in v)
    x0, x1 = sorted((x0, x1))
    y0, y1 = sorted((y0, y1))
    if x0 < -1 or y0 < -1 or x1 > page.width + 1 or y1 > page.height + 1:
        raise FormPdfError(f"{what} is outside the page.")
    if x1 - x0 < MIN_SIDE or y1 - y0 < MIN_SIDE:
        raise FormPdfError(f"{what} is too small.")
    return [round(max(0.0, x0), 2), round(max(0.0, y0), 2), round(min(page.width, x1), 2), round(min(page.height, y1), 2)]


def read_box(d: Path, page: int, rect: Any) -> dict[str, Any]:
    """The printed words inside a box (text layer, else OCR of just that region)."""
    from .freeform import ocr_available

    with _doc(d) as doc:
        if not 0 <= page < doc.page_count:
            raise FormPdfError("No such page.")
        pg = doc[page]
        r = pymupdf.Rect(_rect(rect, pg.rect, "Box"))
        text = re.sub(r"\s+", " ", pg.get_textbox(r) or "").strip()
        if text or not ocr_available():
            return {"text": text, "ocr": False}
        try:  # only the box, at 300 dpi: a few hundred ms, not a whole-page OCR
            pix = pg.get_pixmap(clip=r, dpi=300)
            ocr = pymupdf.open("pdf", pix.pdfocr_tobytes(language=os.environ.get("OCR_LANGUAGES", "eng+hin+mar"),
                                                           tessdata=os.environ.get("TESSDATA_PREFIX") or None))
            text = re.sub(r"\s+", " ", ocr[0].get_text("text")).strip()
        except Exception:  # noqa: BLE001  OCR is a convenience: the supervisor types the label instead
            text = ""
        return {"text": text, "ocr": True}


def layout_for(d: Path, f: dict[str, Any], place: dict[str, Any], old: dict[str, Any] | None = None) -> dict[str, Any]:
    """A layout entry from a drawn placement. text-like answers: written in `rect`; yes/no: "Yes"/"No" written in
    `rect`, or the printed Yes / No circled when `option_rects` are drawn; choices: the chosen printed option circled
    (`option_rects`, one per option in the question's order; null keeps an option's current box)."""
    if f.get("group"):
        raise FormPdfError("Per-person rows of a household table cannot be placed by hand yet.")
    with _doc(d) as doc:
        page_no = place.get("page")
        if not isinstance(page_no, int) or not 0 <= page_no < doc.page_count:
            raise FormPdfError("No such page.")
        pg = doc[page_no].rect
    lay: dict[str, Any] = {"page": page_no, "manual": True}
    if place.get("label_rect") is not None:
        lay["label_rect"] = _rect(place["label_rect"], pg, "Question box")
    elif old and old.get("label_rect"):
        lay["label_rect"] = old["label_rect"]
    opts = f.get("options") or []
    drawn = place.get("option_rects")
    if f["type"] in ("choice", "multi") or (f["type"] == "yesno" and drawn):
        if not isinstance(drawn, list) or len(drawn) != len(opts):
            raise FormPdfError("Draw one box around each printed option.")
        before = (old or {}).get("options") or {}
        lay["kind"], lay["options"] = "circle", {}
        for o, r in zip(opts, drawn):
            if r is not None:
                lay["options"][o["value"]] = [_rect(r, pg, "Option box")]
            elif before.get(o["value"]):
                lay["options"][o["value"]] = before[o["value"]]
        if not lay["options"]:
            raise FormPdfError("Draw at least one option box.")
        for o in opts:  # options without a printed place are written beside the others and ringed
            if o["value"] in lay["options"]:
                o.pop("on_pdf", None)
            else:
                o["on_pdf"] = False
        return lay
    rect = place.get("rect") if place.get("rect") is not None else (old or {}).get("rect")
    lay["kind"] = "yesno" if f["type"] == "yesno" else "text"
    lay["rect"] = _rect(rect, pg, "Answer box")
    return lay


def set_place(d: Path, field_id: str, place: dict[str, Any]) -> dict[str, Any]:
    """Move or resize where an existing question's answer goes on the PDF (drafts only)."""
    form, layout = _load(d, "form.json"), _load(d, "layout.json")
    f = next((x for x in form.get("fields", []) if x["id"] == field_id), None)
    if f is None:
        raise FormPdfError("Unknown question.")
    old = layout.get(field_id)
    if old and (old.get("kind") not in MOVABLE or old.get("drawn") or "sheet" in old):
        raise FormPdfError("This answer place is fixed by the PDF (a fillable field, a scored row or a table row).")
    layout[field_id] = layout_for(d, f, place, old)
    if layout[field_id]["kind"] == "circle":  # on_pdf flags of the options may have changed
        (d / "form.json").write_text(json.dumps(form, ensure_ascii=False, indent=1), encoding="utf-8")
    (d / "layout.json").write_text(json.dumps(layout, ensure_ascii=False, indent=1), encoding="utf-8")
    from ..forms import reload_form

    reload_form()
    return layout[field_id]
