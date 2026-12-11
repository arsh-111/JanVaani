"""Ingest a form PDF (questionnaire + layout + the PDF itself as fill template) into a version folder.

An upload from the app becomes a *draft* version in the form library (forms/registry.py): the supervisor reviews
what was read, edits each question (label, spoken prompts in each language, type, required, options, include /
exclude) and then publishes it. Nothing a newly parsed PDF produced reaches an interview unchecked.
The command line (`python -m app.pdfform ingest`) still writes straight to the built-in form folder.
"""
from __future__ import annotations

import json
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

from ..forms import BUNDLED_DIR, PREFILL_SOURCES, reload_form, worker_field

MAX_BYTES = 25 * 1024 * 1024


class FormPdfError(ValueError):
    pass


def ingest(pdf: bytes, filename: str, target: Path,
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
        scanned = any("scanned" in str(p.get("role")) for p in analysis["pages"]) or bool(analysis.get("ocr", {}).get("pages"))
        ocr = analysis.get("ocr", {})
        raise FormPdfError("No questions found in this PDF." + (
            " Its pages have no text layer (scanned or printed as pictures) and nothing could be read from them; please upload the digital (text or fillable) version"
            " of the form" + ("." if ocr.get("available") else
                              ", or enable OCR (build the backend with WITH_OCR=true).")
            if scanned else ""))
    form, layout, report = build(analysis, translate=translate)
    form["source"]["filename"] = filename
    report["source"] = {"filename": filename, "sha256": analysis["sha256"], "page_count": analysis["page_count"]}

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


# ------------------------------------------------------------------ draft -> review -> publish
EDITABLE_TYPES = {"text", "int", "number", "date", "phone", "pincode", "email", "identifier",
                  "abha_number", "abha_address", "lgd_code", "hfr_id"}  # free answers
KINDS = {"person_name", "place", "facility", "address", "text"}


def read_draft(d: Path) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]] | None:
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


def edit_draft_field(d: Path, field_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    """Apply a supervisor's edit to one question of the draft. Scored and derived questions keep their type and
    options (they come from the PDF's own scores); fillable choice fields keep their option values (the PDF's)."""
    draft = read_draft(d)
    if not draft:
        raise FormPdfError("There is no draft form to edit.")
    form = draft[0]
    f = next((x for x in form["fields"] if x["id"] == field_id), None)
    if f is None:
        raise FormPdfError("Unknown question.")
    fixed = bool(f.get("scored")) or f["type"] == "derived"
    f["human"] = True  # the supervisor's own: form AI never changes it again
    if "label" in patch:
        f["label"] = {**f.get("label", {}), **_texts(patch["label"], "Label")}
    if "prompts" in patch:
        f["prompts"] = {**f.get("prompts", {}), **_texts(patch["prompts"], "Question")}
    if "required" in patch:
        f["required"] = bool(patch["required"])
    if "include" in patch:
        if patch["include"]:
            f.pop("excluded", None)
            f.pop("ai_note", None)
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
    _who_answers(f, patch, fixed)
    (d / "form.json").write_text(json.dumps(form, ensure_ascii=False, indent=1), encoding="utf-8")
    reload_form()
    return f


def _who_answers(f: dict[str, Any], patch: dict[str, Any], fixed: bool) -> None:
    """Answered by the family or by the interviewer, and for the interviewer which profile detail fills it in.
    Any choice here confirms the upload's suggestion."""
    if "answered_by" in patch:
        who = patch["answered_by"]
        if who not in ("worker", "respondent"):
            raise FormPdfError("A question is answered by the family (respondent) or the interviewer (worker).")
        if who == "worker" and fixed:
            raise FormPdfError("A scored question is answered by the family.")
        if who == "worker":
            f["answered_by"] = "worker"
        else:
            f.pop("answered_by", None)
            f.pop("prefill", None)
        f.pop("worker_suggested", None)
    if "prefill" in patch:
        src = patch["prefill"] or None
        if src and not worker_field(f) and patch.get("answered_by") != "worker":
            raise FormPdfError("Only the interviewer's own questions are filled from their profile.")
        if src and src not in PREFILL_SOURCES:
            raise FormPdfError("Unknown profile detail.")
        if src:
            f["answered_by"], f["prefill"] = "worker", src
        else:
            f.pop("prefill", None)
        f.pop("worker_suggested", None)
    src = f.get("prefill")
    if src and (f["type"] != "date" if src == "today" else f["type"] != "text"):
        raise FormPdfError("Today's date fills a date question; a profile detail fills a text question.")


ADDED_SECTION = {"id": "added", "title": {"en": "Additional questions", "hi": "अतिरिक्त प्रश्न", "mr": "अतिरिक्त प्रश्न"}}
ADD_TYPES = EDITABLE_TYPES | {"choice", "multi", "yesno"}


def _texts_any(v: Any, what: str) -> dict[str, str]:
    """Texts typed in any of the three languages. The "en" slot is the questionnaire's key: when no English is
    given it holds the typed wording, like a form printed in Marathi / Hindi (translation fills it later)."""
    if not isinstance(v, dict):
        raise FormPdfError(f"{what} must be texts per language.")
    out = {k: t.strip()[:300] for k, t in v.items() if k in ("en", "hi", "mr") and isinstance(t, str) and t.strip()}
    if not out:
        raise FormPdfError(f"{what} is empty.")
    out.setdefault("en", out.get("mr") or out.get("hi"))
    return out


def add_draft_field(d: Path, spec: dict[str, Any]) -> dict[str, Any]:
    """A question the PDF reader missed, added by the supervisor. With `place` (boxes drawn on the page, see
    marker.layout_for) it is filled in place like any other; without, it is printed on an "Additional questions"
    page at the end of the filled form (fill.py), for questions the paper does not print at all."""
    import copy

    from .build import load_lexicon, slug

    draft = read_draft(d)
    if not draft:
        raise FormPdfError("There is no draft form to add to.")
    form = draft[0]
    typ = spec.get("type") or "text"
    if typ not in ADD_TYPES:
        raise FormPdfError("Answer type must be one of: " + ", ".join(sorted(ADD_TYPES)) + ".")
    label = _texts_any(spec.get("label"), "Question label")
    prompts = _texts_any(spec["prompts"], "Spoken question") if spec.get("prompts") else {
        k: v if v.rstrip().endswith("?") else v.rstrip() + "?" for k, v in label.items()}
    taken = {f["id"] for f in form["fields"]}
    fid = "added_" + (slug(label["en"], 28) or "question")
    while fid in taken:
        fid += "_x"
    f: dict[str, Any] = {"id": fid, "added": True, "generated": True, "type": typ, "required": bool(spec.get("required")),
                         "label": label, "prompts": prompts}
    if typ == "text":
        kind = spec.get("kind") or "text"
        if kind not in KINDS:
            raise FormPdfError("Kind applies to text answers: person_name, place, facility, address or text.")
        f["kind"] = kind
    if typ == "identifier":
        f["sensitive"] = True  # masked on screen and on paper
    if typ == "yesno":
        f["options"] = copy.deepcopy(form.get("option_sets", {}).get("yes_no") or load_lexicon()["option_sets"]["yes_no"])
    elif typ in ("choice", "multi"):
        opts = []
        for o in spec.get("options") or []:
            ol = _texts_any(o.get("label"), "Option")
            value = re.sub(r"[^a-z0-9]+", "_", ol["en"].lower()).strip("_")[:24] or f"option_{len(opts) + 1}"
            opts.append({"value": value, "label": ol, "on_pdf": False,
                         "synonyms": {k: [t.lower()] for k, t in ol.items()}})
        if len(opts) < 2 or len({o["value"] for o in opts}) != len(opts):
            raise FormPdfError("A choice needs at least two different options.")
        f["options"] = opts
    sid = spec.get("section")
    if sid and not any(s["id"] == sid for s in form["sections"]):
        raise FormPdfError("Unknown section.")
    if not sid:
        sid = ADDED_SECTION["id"]
        if not any(s["id"] == sid for s in form["sections"]):
            form["sections"].append(copy.deepcopy(ADDED_SECTION))
    f["section"] = sid
    lay = None
    if spec.get("place"):
        from .marker import layout_for

        lay = layout_for(d, f, spec["place"])  # checked before anything is written
    last = max((i for i, x in enumerate(form["fields"]) if x["section"] == sid), default=len(form["fields"]) - 1)
    form["fields"].insert(last + 1, f)
    if lay is not None:
        layout = json.loads((d / "layout.json").read_text(encoding="utf-8")) if (d / "layout.json").exists() else {}
        layout[fid] = lay
        (d / "layout.json").write_text(json.dumps(layout, ensure_ascii=False, indent=1), encoding="utf-8")
    (d / "form.json").write_text(json.dumps(form, ensure_ascii=False, indent=1), encoding="utf-8")
    reload_form()
    return f


def edit_draft_form(d: Path, patch: dict[str, Any]) -> dict[str, Any]:
    """Form-level edits of a draft: title / short title (each language) and how many members a household block
    may record in one interview (beyond the rows of one sheet, extra copies of the form are printed)."""
    draft = read_draft(d)
    if not draft:
        raise FormPdfError("There is no draft form to edit.")
    form = draft[0]
    for key in ("title", "short_title"):
        if key in patch:
            form[key] = {**form.get(key, {}), **_texts(patch[key], "Title")}
    for gid, n in (patch.get("group_max") or {}).items():
        g = next((g for g in form.get("groups", []) if g["id"] == gid), None)
        if g is None:
            raise FormPdfError("Unknown household block.")
        if not 1 <= int(n) <= 40:
            raise FormPdfError("A household block can record 1 to 40 members.")
        g["max"] = int(n)
        count = next((f for f in form["fields"] if f["id"] == g["count_field"]), None)
        if count is not None:
            count.setdefault("validation", {})["max"] = int(n)
    (d / "form.json").write_text(json.dumps(form, ensure_ascii=False, indent=1), encoding="utf-8")
    reload_form()
    return form


def _blocked_by(form: dict[str, Any], gone: set[str]) -> dict[str, Any] | None:
    """A kept question that still needs one of `gone` (its condition, bands, derived score or a group's member
    count), else None."""
    from ..forms import condition_fields

    counts = {g["count_field"]: g for g in form.get("groups", []) if g.get("count_field")}
    for f in form["fields"]:
        if f["id"] in gone or f.get("excluded"):
            continue
        needs = condition_fields(f.get("applies_if")) | {f.get("derived_from"), (f.get("bands_by") or {}).get("field")}
        if f.get("group"):
            needs |= {g for g, grp in counts.items() if grp["id"] == f["group"]}
        if needs & gone:
            return f
    return None


def _write(d: Path, form: dict[str, Any], layout: dict[str, Any], gone: set[str]) -> None:
    form["fields"] = [f for f in form["fields"] if f["id"] not in gone]
    form["sections"] = [s for s in form["sections"] if any(f["section"] == s["id"] for f in form["fields"])]
    (d / "form.json").write_text(json.dumps(form, ensure_ascii=False, indent=1), encoding="utf-8")
    (d / "layout.json").write_text(json.dumps({k: v for k, v in layout.items() if k not in gone},
                                              ensure_ascii=False, indent=1), encoding="utf-8")
    reload_form()


def delete_draft_field(d: Path, field_id: str) -> dict[str, Any]:
    """Remove a question from the draft for good, with where it goes on the PDF (published versions keep theirs).
    Refused while another question depends on it, or when it is the last one."""
    draft = read_draft(d)
    if not draft:
        raise FormPdfError("There is no draft form to edit.")
    form, layout, _ = draft
    f = next((x for x in form["fields"] if x["id"] == field_id), None)
    if f is None:
        raise FormPdfError("Unknown question.")
    if len(form["fields"]) == 1:
        raise FormPdfError("Keep at least one question.")
    user = _blocked_by(form, {field_id})
    if user is not None:
        raise FormPdfError(f"'{user['label']['en']}' depends on this question; delete or change that one first.")
    _write(d, form, layout, {field_id})
    return f


def finalize_draft(d: Path) -> dict[str, Any]:
    """Before publishing: drop excluded questions (and where they go on the PDF). Refused while a kept question
    still depends on an excluded one (its condition, bands, derived score or a group's member count)."""
    draft = read_draft(d)
    if not draft:
        raise FormPdfError("There is no draft form to publish.")
    form, layout, report = draft
    out = {f["id"] for f in form["fields"] if f.get("excluded")}
    if len(out) == len(form["fields"]):
        raise FormPdfError("Keep at least one question.")
    f = _blocked_by(form, out)
    if f is not None:
        raise FormPdfError(f"'{f['label']['en']}' depends on an excluded question; include it again first.")
    _write(d, form, layout, out)
    return report


def bundled_pdf() -> Path:
    return BUNDLED_DIR.parent / "official" / "cbac_official.pdf"
