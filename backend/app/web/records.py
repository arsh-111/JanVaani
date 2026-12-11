"""Interviews and their records: start, list, view, edit, supervisor review, consent, submit, PDF."""
from __future__ import annotations

import os
import time
from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from .common import audit_line, utc_iso
from .. import bodylimit, providers, review, scoring
from ..auth import current_user, require_role, user_from_token
from ..config import settings
from ..db import ConfirmedAnswer, Correction, ExtractedAnswer, Record, Transcript, User, audit, get_db
from ..forms import (COMPUTED, FormSpec, LANGS, applicable_fields, apply_rules, get_form as form_at, phrase, registry,
    worker_field)
from ..services.live import LIVE, SESSIONS
from ..services.records import (AUDIO_DIR, RECORDS_PAGE, RECORDS_PAGE_MAX, edit_record, filled_pdf, form_pages,
    load_record, owned, view_filter)
from ..services import worker
from ..session import display_value
from ..validation import validate_field, validate_record, warnings_for

router = APIRouter()


class ConsentIn(BaseModel):
    """What the family agreed to, after the worker read out the notice (notice_version) in `language`."""
    screening: bool  # being asked the questions and the answers recorded: required to start an interview
    share: bool = False  # the record being shared with government health systems (ABDM, NCD portal): export
    notice_version: str = Field(min_length=1, max_length=32)
    language: Literal["en", "hi", "mr"] = "mr"


class SessionIn(BaseModel):
    lang: str = "mr"
    form_id: str | None = None  # which form to interview on (default: the default form, CBAC)
    consent: ConsentIn | None = None  # None: an older client; the record then can never be exported
    # The interviewer's own details from the "Before you start" card (None: an older client, the profile is used)
    worker_values: dict[str, Any] | None = None
    remember: bool = False  # save details the interviewer typed to their profile (not badge number / district)


def _consent_doc(c: ConsentIn, user: User) -> dict[str, Any]:
    return {**c.model_dump(), "recorded_at": datetime.now(timezone.utc).isoformat(), "recorded_by": user.id,
            "method": "verbal, recorded by the field worker"}


def _interview_version(db: Any, form_id: str | None) -> Any:
    """The form version a new interview runs on: the latest published one (404 when there is none)."""
    from ..db import FormDef

    f = db.get(FormDef, form_id or registry.BUILTIN_ID)
    v = registry.latest_published(db, f.id) if f is not None and f.status == "active" else None
    if v is None and form_id is None:  # no CBAC: the first published form
        pub = registry.published(db)
        v = pub[0][1] if pub else None
    if v is None:
        raise HTTPException(status_code=404, detail="That form is not available for interviews")
    return v


@router.get("/api/sessions/worker-details")
def worker_details(form_id: str | None = None, user: User = Depends(require_role("asha"))) -> dict[str, Any]:
    """The interviewer's own questions on this form, with the values their profile gives (the start card)."""
    with get_db() as db:
        v = _interview_version(db, form_id)
    return {"form_id": v.form_id, "form_version": v.version,
            "fields": worker.details(form_at(registry.dir_of(v)), user)}


@router.post("/api/sessions")
def create_session(body: SessionIn, user: User = Depends(require_role("asha"))) -> dict[str, Any]:
    """A new interview on the latest published version of a form; the record stays on that version for good.
    The interviewer's own details are stored first, so the family is never asked them."""
    if body.consent is not None and not body.consent.screening:
        raise HTTPException(status_code=422, detail="The family did not agree: the interview is not started.")
    with get_db() as db:
        v = _interview_version(db, body.form_id)
        answers, meta, remember = worker.initial_answers(form_at(registry.dir_of(v)), user, body.worker_values)
        rec = Record(created_by=user.id, language=body.lang if body.lang in LANGS else "mr", form_id=v.form_id,
                     form_version=v.version, consent=_consent_doc(body.consent, user) if body.consent else None,
                     answers=answers, field_meta=meta)
        db.add(rec)
        if body.remember and remember and (u := db.get(User, user.id)):
            u.profile = {**(u.profile or {}), **remember}
        db.commit()
        if body.consent:
            audit(db, "consent", user.id, rec.id, screening=True, share=body.consent.share,
                  notice=body.consent.notice_version)
        audit(db, "session_start", user.id, rec.id, lang=rec.language, stt=providers.stt_status()["active"],
              form_id=v.form_id, version=v.version)
        return {"record_id": rec.id, "ws_path": f"/ws/session/{rec.id}", "stt": providers.stt_status(),
                "tts": providers.tts_status(), "mock": settings.mock, "form_id": v.form_id, "form_version": v.version}


def record_view(rec: Record, form: FormSpec, lang: str | None = None) -> dict[str, Any]:
    lang = lang or rec.language
    answers = rec.answers or {}
    with get_db() as db:
        transcripts = db.scalars(select(Transcript).where(Transcript.record_id == rec.id).order_by(Transcript.id)).all()
        extracted = db.scalars(select(ExtractedAnswer).where(ExtractedAnswer.record_id == rec.id)
                               .order_by(ExtractedAnswer.id)).all()
    last_extracted = {e.field_id: {"value": e.value, "confidence": e.confidence, "method": e.method} for e in extracted}
    items = []
    for f in applicable_fields(answers, form):
        meta = (rec.field_meta or {}).get(f["id"], {})
        items.append({"field_id": f["id"], "section": f["section"], "label": f["label"][lang], "type": f["type"],
                      "value": answers.get(f["id"]), "display": display_value(f, answers.get(f["id"]), lang),
                      "transcript": meta.get("transcript", ""), "confidence": meta.get("confidence"),
                      "status": meta.get("status", "pending"), "method": meta.get("method"),
                      "extracted": last_extracted.get(f["id"]), "sensitive": bool(f.get("sensitive")),
                      "worker": worker_field(f),  # the interviewer's own detail
                      "options": [{"value": o["value"], "label": o["label"][lang]} for o in f.get("options", [])]})
    issues = validate_record(answers, form=form)
    reasons = {o["field_id"]: o["reason"] for o in review.open_items(answers, rec.field_meta or {}, form)}
    for it in items:
        it["needs_look"] = reasons.get(it["field_id"])
        it["reviewed_by"] = (rec.field_meta or {}).get(it["field_id"], {}).get("reviewed_by")
    form_meta = form
    return {"id": rec.id, "status": rec.status, "locked": rec.locked, "language": rec.language, "answers": answers,
            "consent": rec.consent,
            "form": {"form_id": form_meta.get("form_id"), "version": form_meta.get("library_version", 1),
                     "title": form_meta.get("short_title") or form_meta.get("title", {})},
            "sections": [{"id": s["id"], "title": s["title"]} for s in form_meta.get("sections", [])],
            "items": items, "issues": [i.model_dump() for i in issues], "flags": rec.flags or [],
            "warnings": [{**w.model_dump(), "message": phrase(lang, w.phrase) if w.phrase else w.message}
                         for w in warnings_for(answers, form=form)], "score": scoring.compute(answers, form),
            "created_at": rec.created_at.isoformat() if rec.created_at else None,
            "submitted_at": rec.submitted_at.isoformat() if rec.submitted_at else None,
            "transcripts": [{"text": t.text, "speaker": t.speaker, "field_id": t.field_id, "confidence": t.confidence}
                            for t in transcripts][-200:]}


@router.get("/api/records")
def list_records(flagged: bool = False, view: Literal["review", "all", "drafts"] | None = None,
                 limit: int = Query(default=RECORDS_PAGE, ge=1, le=RECORDS_PAGE_MAX),
                 before: datetime | None = None, before_id: str | None = None,
                 user: User = Depends(current_user)) -> list[dict[str, Any]]:
    """Newest first, one page at a time: for the next page pass the last row's `created_at` as `before` and its `id`
    as `before_id`. view: "review" (answers still need a look; = flagged=true), "all" (no abandoned drafts) or
    "drafts" (started and abandoned more than a day ago)."""
    view = view or ("review" if flagged else "all")
    q = view_filter(owned(select(Record), user), view)
    if before is not None:
        at = before if before.tzinfo else before.replace(tzinfo=timezone.utc)
        q = q.where((Record.created_at < at) | ((Record.created_at == at) & (Record.id < (before_id or ""))))
    q = q.order_by(Record.created_at.desc(), Record.id.desc()).limit(limit)
    with get_db() as db:
        recs = db.scalars(q).all()
        names = dict(db.execute(select(User.id, User.full_name).where(User.id.in_({r.created_by for r in recs}))).all())
        forms = {}
        for r in recs:  # one form file read per form version on the page, not per record
            key = (r.form_id, r.form_version)
            if key not in forms:
                meta = form_at(registry.record_dir(db, r))
                forms[key] = (meta.get("form_id"), meta.get("short_title") or meta.get("title", {}))
    now = datetime.now(timezone.utc)
    return [{"id": r.id, "status": r.status, "flags": list(r.flags or []), "name": r.summary_name,
             "form_id": forms[(r.form_id, r.form_version)][0], "form_title": forms[(r.form_id, r.form_version)][1],
             "asha": names.get(r.created_by), "score": r.summary_score,
             "created_at": utc_iso(r.created_at) if r.created_at else None, "locked": r.locked,
             "to_review": 0 if (draft := review.is_draft(r.status, r.updated_at, now)) else (r.to_review or 0),
             "draft": draft} for r in recs]


@router.get("/api/records/counts")
def record_counts(user: User = Depends(current_user)) -> dict[str, int]:
    """How many records each list view holds (the badges), without loading them."""
    from sqlalchemy import func

    with get_db() as db:
        return {v: db.scalar(view_filter(owned(select(func.count()).select_from(Record), user), v)) or 0
                for v in ("review", "all", "drafts")}


@router.get("/api/records/{record_id}")
def get_record(record_id: str, lang: str | None = None, user: User = Depends(current_user)) -> dict[str, Any]:
    return record_view(*load_record(record_id, user), lang)


class PatchIn(BaseModel):
    answers: dict[str, Any]
    lang: str | None = None


@router.patch("/api/records/{record_id}")
async def patch_record(record_id: str, body: PatchIn, user: User = Depends(require_role("asha"))) -> dict[str, Any]:
    rec, form = load_record(record_id, user)
    if rec.locked:
        raise HTTPException(status_code=409, detail="Record is submitted and locked")
    by_id = form["by_id"]
    errors: list[dict[str, Any]] = []

    def edit(answers: dict[str, Any], meta: dict[str, Any]) -> list[tuple[str, Any, Any]]:
        changes = []
        for fid, value in body.answers.items():
            if fid not in by_id or by_id[fid]["type"] in COMPUTED:
                continue
            coerced, issues = validate_field(fid, value, {**answers}, form=form)
            if issues and not (issues[0].code == "missing" and value in (None, "")):
                errors.extend(i.model_dump() for i in issues)
                continue
            if answers.get(fid) != coerced:
                changes.append((fid, answers.get(fid), coerced))
                answers[fid] = coerced
                meta.setdefault(fid, {})
                meta[fid].update(status="edited", confidence=1.0, method="manual", value=coerced)
        apply_rules(answers, meta, form)  # derived scores + drop answers whose condition no longer holds
        return changes

    if not await edit_record(record_id, rec, edit, user.id, "edit",
                              lambda: {"fields": list(body.answers.keys()), "rejected": len(errors)}):
        raise HTTPException(status_code=409, detail="Record is submitted and locked")
    view = record_view(*load_record(record_id, user), body.lang)
    view["patch_errors"] = errors
    return view


class ReviewIn(BaseModel):
    field_id: str
    action: str  # confirm | correct
    value: Any = None
    lang: str | None = None


@router.post("/api/records/{record_id}/review")
async def review_answer(record_id: str, body: ReviewIn, user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    """Supervisor confirms an answer as heard, or corrects it. Allowed on submitted records; audited."""
    rec, form = load_record(record_id, user)  # the record's own form version
    f = review.field(body.field_id, form)
    if not f or body.action not in ("confirm", "correct"):
        raise HTTPException(status_code=422, detail="Unknown question or action")

    def edit(answers: dict[str, Any], meta: dict[str, Any]) -> list[tuple[str, Any, Any]]:
        if body.action == "confirm":
            if review._empty(answers.get(body.field_id)) and f.get("required"):
                raise HTTPException(status_code=422, detail="Nothing to confirm: enter the answer instead")
            review.mark_reviewed(meta, body.field_id, user.id, "confirm", answers.get(body.field_id))
            return []
        coerced, issues = validate_field(body.field_id, body.value, dict(answers), form=form)
        if issues:
            raise HTTPException(status_code=422, detail={"issues": [i.model_dump() for i in issues]})
        changes = [(body.field_id, answers.get(body.field_id), coerced)] if answers.get(body.field_id) != coerced else []
        answers[body.field_id] = coerced
        apply_rules(answers, meta, form)
        review.mark_reviewed(meta, body.field_id, user.id, "correct", coerced)
        return changes

    if not await edit_record(record_id, rec, edit, user.id, f"review_{body.action}", lambda: {"field": body.field_id}):
        raise HTTPException(status_code=404, detail="Record not found")
    return record_view(*load_record(record_id, user), body.lang)


@router.delete("/api/records/{record_id}", status_code=204)
def remove_record(record_id: str, user: User = Depends(require_role("supervisor"))) -> Response:
    """Supervisor removes an interview permanently: the record, its transcripts, extracted / confirmed answers,
    corrections and any saved offline audio. The audit log keeps only that it was removed, by whom (no content)."""
    if record_id in LIVE:
        raise HTTPException(status_code=409, detail={"code": "record_in_use"})  # open on an ASHA's device now
    with get_db() as db:
        rec = db.get(Record, record_id)
        if not rec:
            raise HTTPException(status_code=404, detail="Record not found")
        status = rec.status
        for model in (Transcript, ExtractedAnswer, ConfirmedAnswer, Correction):
            db.query(model).filter(model.record_id == record_id).delete(synchronize_session=False)
        db.delete(rec)
        db.commit()
        for f in AUDIO_DIR.glob(f"{record_id}-*.pcm") if AUDIO_DIR.exists() else []:
            f.unlink(missing_ok=True)
        audit(db, "record_removed", user.id, record_id, status=status)
    SESSIONS.pop(record_id, None)
    return Response(status_code=204)


@router.post("/api/records/{record_id}/consent")
def record_consent(record_id: str, body: ConsentIn, user: User = Depends(current_user)) -> dict[str, Any]:
    """Record (or change) the family's consent. Before submitting, the worker who owns the record may record it
    (e.g. on an interview resumed from before consent was asked). Sharing can be withdrawn at any time, by the worker
    or a supervisor; once submitted, sharing can no longer be granted afterwards."""
    load_record(record_id, user)
    with get_db() as db:
        rec = db.get(Record, record_id)
        before = rec.consent or {}
        if rec.locked:
            if body.share or body.screening is not before.get("screening", False):
                raise HTTPException(status_code=409, detail="Submitted: sharing can only be withdrawn now.")
        elif user.role != "asha" or rec.created_by != user.id:
            raise HTTPException(status_code=403, detail="Only the worker interviewing the family records consent")
        rec.consent = _consent_doc(body, user)
        db.commit()
        audit(db, "consent", user.id, rec.id, screening=body.screening, share=body.share, notice=body.notice_version)
        return {"consent": rec.consent}


@router.post("/api/records/{record_id}/submit")
def submit_record(record_id: str, user: User = Depends(require_role("asha"))) -> dict[str, Any]:
    rec, form = load_record(record_id, user)
    if rec.locked:
        raise HTTPException(status_code=409, detail="Already submitted")
    issues = validate_record(rec.answers or {}, form=form)
    if issues:
        raise HTTPException(status_code=422, detail={"message": "Fix these before submitting",
                                                     "issues": [i.model_dump() for i in issues]})
    with get_db() as db:
        rec = db.get(Record, record_id)
        for fid, value in (rec.answers or {}).items():
            db.add(ConfirmedAnswer(record_id=rec.id, field_id=fid, value=value, confirmed_by=user.id))
        rec.locked = True
        rec.status = "submitted"
        rec.submitted_at = datetime.now(timezone.utc)
        db.commit()
        audit(db, "submit", user.id, rec.id, score=scoring.compute(rec.answers, form)["total"])
    SESSIONS.pop(record_id, None)
    return record_view(*load_record(record_id, user))


@router.get("/api/records/{record_id}/pdf")
def record_pdf(record_id: str, request: Request, token: str | None = Query(default=None),
               lang: str | None = None) -> Response:
    # <iframe> can't send an Authorization header, so the token may come as a query param.
    auth = (request.headers.get("authorization") or "").removeprefix("Bearer ").strip()
    user = user_from_token(token or auth)
    if not user:
        raise HTTPException(status_code=401, detail="Not logged in")
    rec, form = load_record(record_id, user)
    pdf = filled_pdf(rec, form, lang)
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{form.get('form_id', 'form')}-{rec.id[:8]}.pdf"', "Cache-Control": "no-store"})


@router.post("/api/records/{record_id}/audio")
async def upload_audio(record_id: str, request: Request, user: User = Depends(require_role("asha"))) -> dict[str, Any]:
    """Offline drafts: the browser keeps PCM audio in IndexedDB and uploads it here when back online."""
    load_record(record_id, user)
    data = await bodylimit.read_body(request, bodylimit.AUDIO_MAX_BYTES)
    if not data:
        raise HTTPException(status_code=400, detail={"code": "empty"})

    def store() -> None:  # disk write off the event loop; a unique name so parts sent in one second never collide
        AUDIO_DIR.mkdir(parents=True, exist_ok=True)
        (AUDIO_DIR / f"{record_id}-{time.time_ns()}.pcm").write_bytes(data)

    await run_in_threadpool(store)
    await run_in_threadpool(audit_line, "save", user.id, record_id, audio_bytes=len(data))
    return {"stored": len(data)}


@router.get("/api/records/{record_id}/pages")
def record_pages(record_id: str, token: str | None = Query(default=None),
                 authorization: str | None = Header(default=None)) -> dict[str, Any]:
    """Pages of the filled form that carry answers (phones that cannot show a PDF inline show these as images)."""
    user = user_from_token(token or (authorization or "").removeprefix("Bearer ").strip())
    if not user:
        raise HTTPException(status_code=401, detail="Not logged in")
    return {"pages": form_pages(load_record(record_id, user)[1])}


@router.get("/api/records/{record_id}/pages/{page}.png")
def record_page_png(record_id: str, page: int, token: str | None = Query(default=None), lang: str | None = None,
                    authorization: str | None = Header(default=None)) -> Response:
    """One page of the filled official form as a PNG (same login rules as the PDF)."""
    user = user_from_token(token or (authorization or "").removeprefix("Bearer ").strip())
    if not user:
        raise HTTPException(status_code=401, detail="Not logged in")
    rec, form = load_record(record_id, user)
    if page not in form_pages(form):
        raise HTTPException(status_code=404, detail="No such form page")
    import pymupdf

    pdf = filled_pdf(rec, form, lang)
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        png = doc[page].get_pixmap(dpi=int(os.environ.get("FORM_PAGE_DPI", "110"))).tobytes("png")
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, no-store"})
