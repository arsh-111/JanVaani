"""PDF output = the official form PDF filled in place (see app/pdfform/fill.py). Kept as the import used by main."""
from __future__ import annotations

from typing import Any


def render_record(answers: dict[str, Any], meta: dict[str, Any] | None = None, lang: str = "en") -> bytes:
    from .pdfform.fill import render_record as fill  # PyMuPDF is imported only when a PDF is actually made

    return fill(answers, meta, lang)
