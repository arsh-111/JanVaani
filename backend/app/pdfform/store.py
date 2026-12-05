"""Ingest an official PDF (questionnaire + layout + the PDF itself as fill template).

An upload from the app becomes a *draft* (FORM_STORE/draft): the supervisor reviews what was read, edits each
question (label, spoken prompts, type, required, options, include / exclude) and then publishes it, which makes it
the active form (FORM_STORE/active). Nothing a newly parsed PDF produced reaches an interview unchecked.
The command line (`python -m app.pdfform ingest`) still writes straight to the bundled active form.
"""
from __future__ import annotations

import json
import re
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
        ocr = analysis.get("ocr", {})
        raise FormPdfError("No questions found in this PDF." + (
            " Its pages are scanned images without a text layer; please upload the digital (text or fillable) version"
            " of the form" + ("." if ocr.get("available") else
                              ", or enable OCR (build the backend with WITH_OCR=true).")
            if scanned else ""))
    form, layout, report = build(analysis, translate=translate)
    form["source"]["filename"] = filename
    report["source"] = {"filename": filename, "sha256": analysis["sha256"], "page_count": analysis["page_count"]}

    target = target or draft_dir()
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
    if target != draft_dir():
        reload_form()
    return report


# ------------------------------------------------------------------ draft -> review -> publish
EDITABLE_TYPES = {"text", "int", "number", "date", "phone", "pincode", "email", "identifier"}  # free answers
KINDS = {"person_name", "place", "facility", "address", "text"}


def draft_dir() -> Path:
    return store_dir() / "draft"


def read_draft() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]] | None:
    d = draft_dir()
    if not (d / "form.json").exists():
        return None
    load = lambda n: json.loads((d / n).read_text(encoding="utf-8")) if (d / n).exists() else {}  # noqa: E731
    return load("form.json"), load("layout.json"), load("report.json")


def _texts(v: Any, what: str) -> dict[str, str]:
    if not isinstance(v, dict) or not all(isinstance(k, str) and isinstance(t, str) for k, t in v.items()):
        raise FormPdfError(f"{what} must be texts per language, e.g. {{\"en\": \"...\", \"mr\": \"...\"}}")
    out = {k: t.strip()[:300] for k, t in v.items() if k in ("en", "hi", "mr") and t.strip()}
    if "en" not in out:
        raise FormPdfError(f"{what} needs an English text")
    return out


def edit_draft_field(field_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    """Apply a supervisor's edit to one question of the draft. Scored and derived questions keep their type and
    options (they come from the PDF's own scores); fillable choice fields keep their option values (the PDF's)."""
    draft = read_draft()
    if not draft:
        raise FormPdfError("There is no draft form to edit.")
    form = draft[0]
    f = next((x for x in form["fields"] if x["id"] == field_id), None)
    if f is None:
        raise FormPdfError("Unknown question.")
    fixed = bool(f.get("scored")) or f["type"] == "derived"
    if "label" in patch:
        f["label"] = {**f.get("label", {}), **_texts(patch["label"], "Label")}
    if "prompts" in patch:
        f["prompts"] = {**f.get("prompts", {}), **_texts(patch["prompts"], "Question")}
    if "required" in patch:
        f["required"] = bool(patch["required"])
    if "include" in patch:
        if patch["include"]:
            f.pop("excluded", None)
        else:
            f["excluded"] = True
    if "kind" in patch:
        if f["type"] != "text" or patch["kind"] not in KINDS:
            raise FormPdfError("Kind applies to text answers: person_name, place, facility, address or text.")
        f["kind"] = patch["kind"]
    if "type" in patch and patch["type"] != f["type"]:
        if fixed or f["type"] not in EDITABLE_TYPES or patch["type"] not in EDITABLE_TYPES:
            raise FormPdfError("This question's type comes from the PDF (options / scores) and cannot be changed.")
        f["type"] = patch["type"]
        if f["type"] != "text":
            f.pop("kind", None)
        f.pop("validation", None)  # ranges / patterns of the old type do not apply to the new one
    if "options" in patch:
        if fixed or f["type"] not in ("choice", "multi"):
            raise FormPdfError("Options can be edited on choice questions without scores only.")
        old = {o["value"]: o for o in f.get("options", [])}
        new = []
        for o in patch["options"]:
            label = _texts(o.get("label"), "Option")
            value = o.get("value") or re.sub(r"[^a-z0-9]+", "_", label["en"].lower()).strip("_")[:24] or "option"
            new.append({**old.get(value, {"value": value, "synonyms": {"en": [label["en"].lower()]}, "on_pdf": False}),
                        "label": label})
        if len(new) < 2 or len({o["value"] for o in new}) != len(new):
            raise FormPdfError("A choice needs at least two different options.")
        f["options"] = new
    (draft_dir() / "form.json").write_text(json.dumps(form, ensure_ascii=False, indent=1), encoding="utf-8")
    return f


def publish_draft() -> dict[str, Any]:
    """Make the reviewed draft the active form. Excluded questions are dropped (and where they go on the PDF);
    refused while a kept question still depends on an excluded one (its condition, bands or derived score)."""
    draft = read_draft()
    if not draft:
        raise FormPdfError("There is no draft form to publish.")
    form, layout, report = draft
    out = {f["id"] for f in form["fields"] if f.get("excluded")}
    keep = [f for f in form["fields"] if not f.get("excluded")]
    if not keep:
        raise FormPdfError("Keep at least one question.")
    from ..forms import condition_fields

    for f in keep:
        needs = condition_fields(f.get("applies_if")) | {f.get("derived_from"), (f.get("bands_by") or {}).get("field")}
        if needs & out:
            raise FormPdfError(f"'{f['label']['en']}' depends on an excluded question; include it again first.")
    form["fields"] = keep
    form["sections"] = [s for s in form["sections"] if any(f["section"] == s["id"] for f in keep)]
    (draft_dir() / "form.json").write_text(json.dumps(form, ensure_ascii=False, indent=1), encoding="utf-8")
    (draft_dir() / "layout.json").write_text(json.dumps({k: v for k, v in layout.items() if k not in out},
                                                        ensure_ascii=False, indent=1), encoding="utf-8")
    target = store_dir() / "active"
    old = target.with_name("active.old")
    shutil.rmtree(old, ignore_errors=True)
    if target.exists():
        shutil.move(str(target), str(old))
    shutil.move(str(draft_dir()), str(target))
    shutil.rmtree(old, ignore_errors=True)
    reload_form()
    return report


def discard_draft() -> None:
    shutil.rmtree(draft_dir(), ignore_errors=True)


def reset_to_bundled() -> None:
    """Forget an uploaded form and go back to the official PDF shipped with the app."""
    shutil.rmtree(store_dir() / "active", ignore_errors=True)
    reload_form()


def bundled_pdf() -> Path:
    return BUNDLED_DIR.parent / "official" / "cbac_official.pdf"
