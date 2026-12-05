"""Forms without ruled tables: "Label: ________" lines, and the OCR pathway for scanned forms.

* label_lines(): a printed label followed by a blank (underscores or dots) or by a colon and empty space
  becomes a text question, with the blank (or the space after the colon) as the place to write. Several blanks on
  one line ("Name ____  Age ___") give several questions. Used only on pages without tables or fillable fields,
  so table forms (CBAC) are read exactly as before.
* ocr_textpage(): scanned pages have no text layer. When OCR is installed (backend image built with
  WITH_OCR=true: Tesseract with English, Hindi and Marathi) and not switched off (OCR_ENABLED=false), PyMuPDF
  OCRs the page and the same readers run on the recognised words. Without OCR the page is reported as scanned.
"""
from __future__ import annotations

import os
import re
import shutil
from typing import Any

import pymupdf

R = lambda r: [round(float(v), 2) for v in r]  # noqa: E731
_BLANK = re.compile(r"^[_.…·]{4,}$|_{4,}")
_MAX_LABEL_WORDS = 8


def label_lines(words: list[tuple], page_width: float, pno: int) -> list[dict[str, Any]]:
    lines: dict[tuple[int, int], list[tuple]] = {}
    for w in words:
        lines.setdefault((w[5], w[6]), []).append(w)
    items: list[dict[str, Any]] = []
    for key in sorted(lines, key=lambda k: (min(w[1] for w in lines[k]), min(w[0] for w in lines[k]))):
        ws = sorted(lines[key], key=lambda w: w[0])
        if len(ws) > 24:
            continue  # a paragraph, not a form line
        y0, y1 = min(w[1] for w in ws), max(w[3] for w in ws)
        label: list[tuple] = []
        for i, w in enumerate(ws):
            if _BLANK.search(w[4]) and label:
                text = " ".join(x[4] for x in label)
                pre = _BLANK.split(w[4])[0]  # "Name:____" written as one word
                if pre:
                    text += " " + pre
                text = text.strip(" :-")
                if text and len(text.split()) <= _MAX_LABEL_WORDS:
                    items.append({"kind": "text", "page": pno, "label": text, "section": "",
                                  "value_rect": R([w[0] + 1, y0 - 1, w[2], y1 + 1]), "cell": R([label[0][0], y0, w[2], y1])})
                label = []
            elif not _BLANK.search(w[4]):
                label.append(w)
        if label and label[-1][4].endswith(":") and len(label) <= _MAX_LABEL_WORDS:  # "Village:" + empty space
            text = " ".join(x[4] for x in label).strip(" :-")
            start, end = label[-1][2] + 6, page_width - 36
            if text and end - start > 40:
                items.append({"kind": "text", "page": pno, "label": text, "section": "",
                              "value_rect": R([start, y0 - 1, end, y1 + 1]), "cell": R([label[0][0], y0, end, y1])})
    return items


def ruled_cells(page: pymupdf.Page, words: list[tuple], pno: int) -> list[dict[str, Any]]:
    """Blank table forms: PyMuPDF's table finder skips a ruled table whose answer column is still empty, which
    is what every blank form looks like. Rebuild the grid from the drawn lines instead: a cell with a label
    followed by an empty cell on its right is a question, and the empty cell is where its answer goes."""
    hs: list[tuple[float, float, float]] = []  # (x0, x1, y)
    vs: list[tuple[float, float, float]] = []  # (x, y0, y1)
    for d in page.get_drawings():
        for it in d["items"]:
            segs = []
            if it[0] == "l":
                segs = [(it[1], it[2])]
            elif it[0] == "re":
                r = it[1]
                segs = [(r.tl, r.tr), (r.bl, r.br), (r.tl, r.bl), (r.tr, r.br)]
            for a, b in segs:
                if abs(a.y - b.y) < 1.5 and abs(a.x - b.x) > 20:
                    hs.append((min(a.x, b.x), max(a.x, b.x), (a.y + b.y) / 2))
                elif abs(a.x - b.x) < 1.5 and abs(a.y - b.y) > 8:
                    vs.append(((a.x + b.x) / 2, min(a.y, b.y), max(a.y, b.y)))
    ys = _merge(sorted(h[2] for h in hs))
    if len(ys) < 2 or len(vs) < 2:
        return []
    items: list[dict[str, Any]] = []
    for top, bottom in zip(ys, ys[1:]):
        xs = _merge(sorted(v[0] for v in vs if v[1] <= top + 2 and v[2] >= bottom - 2))
        cells = [[x0, top, x1, bottom] for x0, x1 in zip(xs, xs[1:]) if x1 - x0 > 8]
        texts = [_clean(" ".join(w[4] for w in sorted(words, key=lambda w: w[0])
                                 if c[0] <= (w[0] + w[2]) / 2 <= c[2] and c[1] <= (w[1] + w[3]) / 2 <= c[3]))
                 for c in cells]
        for i, c in enumerate(cells[:-1]):
            if texts[i] and not texts[i + 1] and len(texts[i].split()) <= 12:
                n = cells[i + 1]
                items.append({"kind": "text", "page": pno, "label": texts[i].strip(" :"), "section": "", "cell": R(c),
                              "value_rect": R([n[0] + 3, n[1] + 0.8, n[2] - 3, n[3] - 0.8])})
    return items


def _merge(values: list[float], tol: float = 2.0) -> list[float]:
    out: list[float] = []
    for v in values:
        if not out or v - out[-1] > tol:
            out.append(v)
    return out


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def ocr_available() -> bool:
    return os.environ.get("OCR_ENABLED", "auto").lower() not in ("false", "0", "off") and bool(shutil.which("tesseract"))


def ocr_textpage(page: pymupdf.Page) -> pymupdf.TextPage | None:
    """OCR a scanned page (None when OCR is not installed / switched off, or fails)."""
    if not ocr_available():
        return None
    try:
        return page.get_textpage_ocr(language=os.environ.get("OCR_LANGUAGES", "eng+hin+mar"), dpi=300, full=True,
                                     tessdata=os.environ.get("TESSDATA_PREFIX") or None)
    except Exception:  # noqa: BLE001  a broken OCR setup must not stop the upload: the page is reported instead
        return None
