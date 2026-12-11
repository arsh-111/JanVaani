"""Exports for government systems: JSON, CSV, FHIR R4, ABDM (submitted, consented records only)."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy import select

from ..auth import require_role
from ..db import AuditLog, Record, User, audit, get_db
from ..forms import form_scope, registry
from ..services.records import load_record

router = APIRouter()


def _export_or_error(fn):
    from ..export.canonical import NotExportable
    from ..export.service import NotApplicable

    try:
        return fn()
    except NotExportable as e:
        raise HTTPException(status_code=409, detail={"message": str(e), "code": e.code}) from e
    except NotApplicable as e:
        raise HTTPException(status_code=422, detail=str(e)) from e


@router.get("/api/records/{record_id}/export")
def export_record(record_id: str, format: Literal["json", "csv", "fhir", "abdm"] = "json",
                  user: User = Depends(require_role("supervisor"))) -> Response:
    """One submitted, consented record as JSON, CSV (+ codebook), FHIR R4 (Questionnaire + QuestionnaireResponse) or
    ABDM documents (WellnessRecord + HealthDocumentRecord). Aadhaar masked, no transcripts. Every export is audited."""
    from ..export import service
    from ..export.canonical import check_exportable

    rec, form = load_record(record_id, user)
    with get_db() as db:
        collector = db.get(User, rec.created_by)
    _export_or_error(lambda: check_exportable(rec))
    with form_scope(form):  # the export builders read the record's form version
        data, media, name = _export_or_error(lambda: service.one(rec, format, collector))
    with get_db() as db:
        audit(db, "export", user.id, rec.id, format=format, records=1, form_id=rec.form_id, version=rec.form_version)
    return Response(data, media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}"',
                                                     "Cache-Control": "no-store"})


@router.get("/api/exports")
def export_records(format: Literal["json", "csv", "fhir", "abdm"] = "json", form_id: str | None = None,
                   date_from: str | None = Query(default=None, alias="from"), date_to: str | None = Query(default=None, alias="to"),
                   user: User = Depends(require_role("supervisor"))) -> Response:
    """Every submitted, consented record (optionally of one form, submitted between `from` and `to`, ISO dates,
    inclusive) in one file. Records that cannot be exported are counted in the manifest, never included."""
    from ..export import service
    from ..export.canonical import NotExportable, check_exportable

    def day(s: str | None, end: bool) -> datetime | None:
        if not s:
            return None
        try:
            d = datetime.fromisoformat(s)
        except ValueError as e:
            raise HTTPException(status_code=422, detail="Dates must be ISO, e.g. 2026-12-01") from e
        if len(s) <= 10 and end:
            d = d.replace(hour=23, minute=59, second=59)
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)

    lo, hi = day(date_from, False), day(date_to, True)
    batch = service.Batch(format)
    with get_db() as db:
        q = select(Record).where(Record.status == "submitted").order_by(Record.submitted_at)
        if form_id:
            q = q.where((Record.form_id == form_id) | ((Record.form_id.is_(None)) & (form_id == registry.BUILTIN_ID)))
        recs = list(db.scalars(q))
        users = {u.id: u for u in db.scalars(select(User))}
        for rec in recs:
            at = rec.submitted_at if rec.submitted_at is None or rec.submitted_at.tzinfo else rec.submitted_at.replace(tzinfo=timezone.utc)
            if (lo and (at is None or at < lo)) or (hi and (at is None or at > hi)):
                continue
            try:
                check_exportable(rec)
            except NotExportable as e:
                batch.skip(e.code)
                continue
            with form_scope(registry.record_dir(db, rec)):
                batch.add(rec, users.get(rec.created_by))
    data, media, name = batch.result()
    with get_db() as db:
        audit(db, "export", user.id, None, format=format, records=len(batch.docs), skipped=batch.skipped,
              form_id=form_id, date_from=date_from, date_to=date_to)
    return Response(data, media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}"',
                                                     "Cache-Control": "no-store"})


@router.get("/api/exports/log")
def export_log(user: User = Depends(require_role("supervisor"))) -> list[dict[str, Any]]:
    """Who exported what, when (the audit trail of exports)."""
    with get_db() as db:
        rows = db.scalars(select(AuditLog).where(AuditLog.action == "export").order_by(AuditLog.id.desc()).limit(500)).all()
        return [{"id": r.id, "user_id": r.user_id, "record_id": r.record_id, "detail": r.detail,
                 "created_at": r.created_at.isoformat()} for r in rows]
