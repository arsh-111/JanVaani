"""Turn records into export files. Every function here expects the record's form version in scope (form_scope)."""
from __future__ import annotations

import io
import json
import zipfile
from datetime import datetime, timezone
from typing import Any

from . import abdm, fhir, tabular
from .canonical import record_doc, safe_answers

FORMATS = ("json", "csv", "fhir", "abdm")


class NotApplicable(Exception):
    pass


def filled_pdf(rec: Any, collector: Any | None) -> bytes:
    """The filled form with every identifier masked (it travels inside the HealthDocumentRecord)."""
    from ..pdf import render_record

    meta = {"record_id": rec.id[:8], "confirmed_by": getattr(collector, "full_name", "") or "",
            "submitted_at": rec.submitted_at.strftime("%Y-%m-%d %H:%M UTC") if rec.submitted_at else ""}
    return render_record(safe_answers(rec.answers or {}), meta, rec.language)


def abdm_documents(rec: Any, doc: dict[str, Any], collector: Any | None) -> dict[str, Any]:
    if not doc["form"]["health"]:
        raise NotApplicable("This form is not marked as a health form: ABDM documents do not apply (Map to standards).")
    out: dict[str, Any] = {}
    wr = abdm.wellness_record(doc)
    if wr is not None:
        out["WellnessRecord"] = wr
    out["HealthDocumentRecord"] = abdm.health_document_record(doc, filled_pdf(rec, collector))
    return out


def one(rec: Any, fmt: str, collector: Any | None) -> tuple[bytes, str, str]:
    """(content, media type, file name) of one record."""
    doc = record_doc(rec, collector)
    name = f"janvaani-{doc['form']['form_id']}-{rec.id[:8]}"
    if fmt == "json":
        return _json(doc), "application/json", f"{name}.json"
    if fmt == "csv":
        part = (f"{doc['form']['form_id']}_v{doc['form']['version']}", tabular.columns(doc["form"]["form_id"]), [tabular.row(doc)])
        return tabular.bundle_zip([part], _manifest([doc], "csv")), "application/zip", f"{name}-csv.zip"
    if fmt == "fhir":
        q = fhir.questionnaire(doc["form"]["form_id"], doc["form"]["version"])
        return _json(fhir.bundle(doc, q)), "application/fhir+json", f"{name}-fhir.json"
    if fmt == "abdm":
        return _json(abdm_documents(rec, doc, collector)), "application/json", f"{name}-abdm.json"
    raise ValueError(fmt)


def _json(x: Any) -> bytes:
    return json.dumps(x, ensure_ascii=False, indent=1).encode("utf-8")


def _manifest(docs: list[dict[str, Any]], fmt: str, skipped: dict[str, int] | None = None) -> dict[str, Any]:
    return {"schema": "janvaani.export/1", "format": fmt, "exported_at": datetime.now(timezone.utc).isoformat(),
            "records": len(docs), "skipped": skipped or {},
            "note": "Submitted records whose family agreed to sharing only. Aadhaar numbers are masked; "
                    "no transcripts are included."}


class Batch:
    """Collects records (possibly on several form versions) for one bulk export file."""

    def __init__(self, fmt: str) -> None:
        self.fmt = fmt
        self.docs: list[dict[str, Any]] = []
        self.csv_parts: dict[str, tuple[list[dict[str, Any]], list[dict[str, str]]]] = {}
        self.questionnaires: dict[str, dict[str, Any]] = {}
        self.fhir_entries: list[dict[str, Any]] = []
        self.abdm_files: dict[str, bytes] = {}
        self.skipped: dict[str, int] = {}

    def add(self, rec: Any, collector: Any | None) -> None:
        """Add one record (its form version in scope)."""
        doc = record_doc(rec, collector)
        self.docs.append(doc)
        key = f"{doc['form']['form_id']}_v{doc['form']['version']}"
        if self.fmt == "csv":
            cols, rows = self.csv_parts.setdefault(key, (tabular.columns(doc["form"]["form_id"]), []))
            rows.append(tabular.row(doc))
        elif self.fmt == "fhir":
            if key not in self.questionnaires:
                q = fhir.questionnaire(doc["form"]["form_id"], doc["form"]["version"])
                self.questionnaires[key] = q
                self.fhir_entries.append({"fullUrl": f"urn:uuid:{q['id']}", "resource": q})
            b = fhir.bundle(doc, self.questionnaires[key])
            self.fhir_entries += b["entry"][1:]  # its Patient and QuestionnaireResponse
        elif self.fmt == "abdm":
            try:
                for kind, bundle in abdm_documents(rec, doc, collector).items():
                    self.abdm_files[f"{rec.id}/{kind}.json"] = _json(bundle)
            except NotApplicable:
                self.docs.pop()
                self.skip("not_health_form")

    def skip(self, reason: str) -> None:
        self.skipped[reason] = self.skipped.get(reason, 0) + 1

    def result(self) -> tuple[bytes, str, str]:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
        manifest = _manifest(self.docs, self.fmt, self.skipped)
        if self.fmt == "json":
            return _json({**manifest, "documents": self.docs}), "application/json", f"janvaani-export-{stamp}.json"
        if self.fmt == "csv":
            parts = [(k, cols, rows) for k, (cols, rows) in self.csv_parts.items()]
            return tabular.bundle_zip(parts, manifest), "application/zip", f"janvaani-export-{stamp}-csv.zip"
        if self.fmt == "fhir":
            b = {"resourceType": "Bundle", "id": fhir.uid("export", stamp, len(self.docs)), "type": "collection",
                 "timestamp": manifest["exported_at"], "entry": self.fhir_entries}
            return _json(b), "application/fhir+json", f"janvaani-export-{stamp}-fhir.json"
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            for name, data in self.abdm_files.items():
                z.writestr(name, data)
            z.writestr("manifest.json", _json(manifest))
        return out.getvalue(), "application/zip", f"janvaani-export-{stamp}-abdm.zip"
