"""Fillable PDFs (AcroForm): read the form's own fields with PyMuPDF (`page.widgets()`).

Most government PDFs that can be filled on a computer carry real fields: their name, type, options and exact
position are in the file, so nothing has to be guessed from the layout. Each field becomes an analysis item:

  text field            -> kind "text"   (type guessed later from the label: date, phone, PIN code, email, ...)
  checkbox              -> kind "yesno"  (checked = Yes)
  radio group           -> kind "choice" (one option per button; its on-state is what gets set)
  combo box / list box  -> kind "choice" (the box's own choices)

Buttons and signature fields are skipped. Labels come from the field's tooltip, else the printed words just
left of (or above) the field, else the field name.
"""
from __future__ import annotations

import re
from typing import Any

import pymupdf

R = lambda r: [round(float(v), 2) for v in r]  # noqa: E731

_TEXT, _CHECK, _RADIO = pymupdf.PDF_WIDGET_TYPE_TEXT, pymupdf.PDF_WIDGET_TYPE_CHECKBOX, pymupdf.PDF_WIDGET_TYPE_RADIOBUTTON
_CHOICE = {pymupdf.PDF_WIDGET_TYPE_COMBOBOX, pymupdf.PDF_WIDGET_TYPE_LISTBOX}
_GENERIC = re.compile(r"^(text|field|check ?box|radio|group|combo|list|untitled)[\s_]*\d*$", re.I)


def _humanize(name: str) -> str:
    name = re.sub(r"[_\-.]+", " ", name.split(".")[-1])
    name = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name)
    return name.strip().capitalize()


def _near_text(words: list[tuple], rect: pymupdf.Rect, side: str = "left") -> str:
    """Printed words on the same line just left (or right) of a field; else the line just above it."""
    cy = (rect.y0 + rect.y1) / 2
    line = [w for w in words if w[1] - 2 <= cy <= w[3] + 2]
    if side == "left":
        cand = sorted((w for w in line if w[2] <= rect.x0 + 2 and rect.x0 - w[2] < 220), key=lambda w: w[0])
    else:
        cand = sorted((w for w in line if w[0] >= rect.x1 - 2 and w[0] - rect.x1 < 160), key=lambda w: w[0])
    if cand:  # the run of words closest to the field (stop at a wide gap)
        run = [cand[-1]] if side == "left" else [cand[0]]
        seq = reversed(cand[:-1]) if side == "left" else iter(cand[1:])
        for w in seq:
            gap = (run[0][0] - w[2]) if side == "left" else (w[0] - run[-1][2])
            if gap > 14:
                break
            run = [w, *run] if side == "left" else [*run, w]
        return " ".join(w[4] for w in run).strip(" :")
    if side == "left":
        above = [w for w in words if 0 <= rect.y0 - w[3] < 16 and w[0] < rect.x1 and w[2] > rect.x0 - 40]
        if above:
            bottom = max(w[3] for w in above)
            return " ".join(w[4] for w in sorted(above, key=lambda w: w[0]) if bottom - w[3] < 4).strip(" :")
    return ""


def _label(w: pymupdf.Widget, words: list[tuple]) -> str:
    tip = (w.field_label or "").strip()
    if tip and not _GENERIC.match(tip):
        return tip
    near = _near_text(words, w.rect, "left")
    if near:
        return near
    if w.field_type == _CHECK:
        right = _near_text(words, w.rect, "right")
        if right:
            return right
    return _humanize(w.field_name or "Field")


def read_widgets(page: pymupdf.Page, pno: int) -> list[dict[str, Any]]:
    """Analysis items for every fillable field on the page, in reading order (top to bottom, left to right)."""
    words = page.get_text("words")
    items: list[dict[str, Any]] = []
    radios: dict[str, dict[str, Any]] = {}
    for w in sorted(page.widgets() or [], key=lambda w: (round(w.rect.y0), w.rect.x0)):
        if not w.field_name:
            continue
        base = {"page": pno, "section": "", "widget": {"name": w.field_name, "rect": R(w.rect)}}
        if w.field_type == _TEXT:
            items.append({**base, "kind": "text", "label": _label(w, words), "value_rect": R(w.rect),
                          "widget": {**base["widget"], "wtype": "text"}})
        elif w.field_type == _CHECK:
            items.append({**base, "kind": "yesno", "label": _label(w, words), "value_rect": R(w.rect),
                          "widget": {**base["widget"], "wtype": "checkbox", "on": w.on_state() or "Yes"}})
        elif w.field_type == _RADIO:  # one group = one question; each button is an option
            on = w.on_state() or ""
            text = _near_text(words, w.rect, "right") or _humanize(str(on)) or str(on)
            g = radios.get(w.field_name)
            if g is None:
                above = _near_text(words, pymupdf.Rect(w.rect.x0, w.rect.y0, w.rect.x1, w.rect.y1), "left")
                g = radios[w.field_name] = {**base, "kind": "choice", "label": (w.field_label or "").strip() or above
                                            or _humanize(w.field_name), "value_rect": R(w.rect),
                                            "widget": {**base["widget"], "wtype": "radio"}, "options": []}
                items.append(g)
            g["options"].append({"text": text, "on": on, "rect": R(w.rect)})
        elif w.field_type in _CHOICE:
            opts = []
            for c in w.choice_values or []:
                export, shown = (c[0], c[1]) if isinstance(c, (list, tuple)) else (c, c)
                opts.append({"text": str(shown), "on": str(export)})
            if opts:
                items.append({**base, "kind": "choice", "label": _label(w, words), "value_rect": R(w.rect),
                              "widget": {**base["widget"], "wtype": "choice"}, "options": opts})
    return items
