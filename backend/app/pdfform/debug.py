"""Calibration aids on the official PDF (the "grids.py" idea, plus an overlay of every detected answer place)."""
from __future__ import annotations

import pymupdf

from ..forms import load_form, load_layout, template_path

RED, GREEN, BLUE, GREY = (0.85, 0.1, 0.1), (0.0, 0.55, 0.2), (0.1, 0.3, 0.9), (0.75, 0.75, 0.75)


def _form_pages(doc: pymupdf.Document) -> list[int]:
    return load_form().get("source", {}).get("form_pages") or list(range(doc.page_count))


def grid(step: int = 50, minor: int = 10) -> bytes:
    """Red coordinate labels every `step` points (PyMuPDF top-left origin), faint lines every `minor` points."""
    doc = pymupdf.open(template_path())
    for pno in _form_pages(doc):
        page = doc[pno]
        w, h = page.rect.width, page.rect.height
        for x in range(0, int(w) + 1, minor):
            page.draw_line((x, 0), (x, h), color=RED if x % step == 0 else GREY, width=0.4 if x % step == 0 else 0.15)
        for y in range(0, int(h) + 1, minor):
            page.draw_line((0, y), (w, y), color=RED if y % step == 0 else GREY, width=0.4 if y % step == 0 else 0.15)
        for x in range(0, int(w) + 1, step):
            for y in range(0, int(h) + 1, step):
                page.insert_text((x + 1.5, y + 7), f"{x},{y}", fontsize=5.5, color=RED)
    return doc.tobytes(garbage=3, deflate=True)


def overlay() -> bytes:
    """Every answer place read from the PDF, labelled with its field id: green = text box, red = circle target,
    blue = score box. Use it to check alignment, and overrides.json to nudge anything."""
    doc = pymupdf.open(template_path())
    layout = load_layout()

    def box(page, r, color, label=None, dashed=False):
        page.draw_rect(pymupdf.Rect(r), color=color, width=0.6, dashes="[2] 0" if dashed else None)
        if label:
            page.insert_text((r[0] + 1, r[1] + 5), label, fontsize=4.5, color=color)

    for fid, lay in layout.items():
        page = doc[lay["page"]]
        if lay["kind"] == "widget":  # fillable field: its own box, and each radio button
            box(page, lay["rect"], BLUE, f"{fid} ({lay['wtype']})")
            for val, r in lay.get("option_rects", {}).items():
                page.draw_oval(pymupdf.Rect(r), color=RED, width=0.6)
        elif lay["kind"] in ("text", "yesno"):
            box(page, lay["rect"], GREEN, fid)
            for key, rects in lay.get("id_types", {}).items():
                for r in rects:
                    page.draw_oval(pymupdf.Rect(r), color=RED, width=0.6)
        elif lay["kind"] == "circle":
            for val, rects in lay["options"].items():
                for r in rects:
                    page.draw_oval(pymupdf.Rect(r[0] - 2.5, r[1], r[2] + 2.5, r[3]), color=RED, width=0.6)
                    page.insert_text((r[0], r[3] + 4), f"{fid}={val}", fontsize=4, color=RED)
        elif lay["kind"] == "scored":
            if lay.get("score_rect"):
                box(page, lay["score_rect"], BLUE, fid)
            if lay.get("note_rect"):
                box(page, lay["note_rect"], GREEN, f"{fid} value", dashed=True)
            for row in lay["rows"]:
                o = row["oval"]
                page.draw_oval(pymupdf.Rect(o[0] - 4.5, o[1], o[2] + 4.5, o[3]), color=RED, width=0.6)
                page.insert_text((o[2] + 6, o[3] - 3), f"{row['key']}", fontsize=4.5, color=RED)
        elif lay["kind"] == "total":
            box(page, lay["rect"], BLUE, "total")
    return doc.tobytes(garbage=3, deflate=True)
