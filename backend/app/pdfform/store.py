"""Ingest an official PDF and make it the active form (questionnaire + layout + the PDF itself as fill template)."""
from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path
from typing import Any

from ..forms import BUNDLED_DIR, reload_form, store_dir

MAX_BYTES = 25 * 1024 * 1024


class FormPdfError(ValueError):
    pass


def ingest(pdf: bytes, filename: str = "form.pdf", target: Path | None = None,
           translate=None) -> dict[str, Any]:
    """Read the PDF, build form/layout, and write them (with the PDF) into `target` atomically."""
    from .analyze import analyze
    from .build import build

    if not pdf.startswith(b"%PDF"):
        raise FormPdfError("That file is not a PDF.")
    if len(pdf) > MAX_BYTES:
        raise FormPdfError("PDF is larger than 25 MB.")
    try:
        analysis = analyze(pdf)
    except Exception as e:  # noqa: BLE001
        raise FormPdfError(f"Could not read the PDF: {e}") from e
    if not analysis["items"]:
        scanned = any("scanned" in str(p.get("role")) for p in analysis["pages"])
        raise FormPdfError("No questions found in this PDF." + (
            " Its pages are scanned images without a text layer; please upload the digital (text) version of the form."
            if scanned else ""))
    form, layout, report = build(analysis, translate=translate)
    form["source"]["filename"] = filename
    report["source"] = {"filename": filename, "sha256": analysis["sha256"], "page_count": analysis["page_count"]}

    target = target or (store_dir() / "active")
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="form-", dir=target.parent))
    (tmp / "template.pdf").write_bytes(pdf)
    for name, data in (("form.json", form), ("layout.json", layout), ("report.json", report),
                       ("analysis.json", analysis)):
        (tmp / name).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    old = target.with_name(target.name + ".old")
    if old.exists():
        shutil.rmtree(old)
    if target.exists():
        overrides = target / "overrides.json"  # hand calibration survives re-ingesting the same layout
        if overrides.exists():
            shutil.copy(overrides, tmp / "overrides.json")
        shutil.move(str(target), str(old))  # rename, or copy when across filesystems/overlay layers
    shutil.move(str(tmp), str(target))
    shutil.rmtree(old, ignore_errors=True)
    reload_form()
    return report


def reset_to_bundled() -> None:
    """Forget an uploaded form and go back to the official PDF shipped with the app."""
    shutil.rmtree(store_dir() / "active", ignore_errors=True)
    reload_form()


def bundled_pdf() -> Path:
    return BUNDLED_DIR.parent / "official" / "cbac_official.pdf"
