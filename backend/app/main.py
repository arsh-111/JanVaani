"""JanVaani API: FastAPI + WebSocket session endpoint."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel
from sqlalchemy import select

from . import accounts, audiogate, providers, review, scoring, speechstatus, ttscache
from .auth import current_user, make_token, require_role, user_from_token, user_public
from .config import settings
from .db import (AshaEmail, AuditLog, ConfirmedAnswer, Correction, ExtractedAnswer, Record, Transcript, User, audit, get_db,
                 init_db, verify_password)
from .forms import (FORMS_DIR, LANGS, active_dir, applicable_fields, apply_rules, display_name, load_form, load_layout,
                    phrase, phrases, public_form)
from .pdf import render_record
from .session import InterviewSession, display_value
from .validation import validate_field, validate_record, warnings_for

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO").upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("JanVaani")


class _RedactQueryStrings(logging.Filter):
    """Server access logs never keep query strings: they can carry a login token (PDF links, older WebSocket
    clients) or spoken text (/api/tts). '/ws/session/abc?token=..' is logged as '/ws/session/abc?<redacted>'."""

    @staticmethod
    def clean(v: Any) -> Any:
        return v.split("?", 1)[0] + "?<redacted>" if isinstance(v, str) and "?" in v and "/" in v else v

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(self.clean(a) for a in record.args)
        elif isinstance(record.msg, str) and "?" in record.msg and not record.args:
            record.msg = " ".join(self.clean(w) for w in record.msg.split(" "))
        return True


for _name in ("uvicorn.access", "uvicorn.error"):
    logging.getLogger(_name).addFilter(_RedactQueryStrings())
SESSIONS: dict[str, InterviewSession] = {}
LIVE: set[str] = set()  # interviews with an open connection right now (an ASHA's device)
AUDIO_DIR = Path(settings.database_url.removeprefix("sqlite:///")).parent / "audio" if settings.database_url.startswith("sqlite:///") else Path("data/audio")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    form = load_form()  # generated from the official PDF (python -m app.pdfform ingest)
    log.info("Form: %s (%d questions) from %s", form["version"], len(form["fields"]),
             form.get("source", {}).get("filename", "?"))
    log.info("JanVaani up: AI_MODE=%s STT=%s LLM=%s", settings.ai_mode, providers.stt_status(), providers.llm_status())
    yield


app = FastAPI(title="JanVaani API", version="1.0.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins.split(","), allow_methods=["*"],
                   allow_headers=["*"])


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):  # never crash the UI with a stack trace
    log.exception("unhandled error on %s", request.url.path)
    return JSONResponse(status_code=500, content={"detail": f"Internal error: {type(exc).__name__}"})


# ------------------------------------------------------------------ meta
@app.get("/api/health")
def health() -> dict[str, Any]:
    stt, llm, tts = providers.stt_status(), providers.llm_status(), providers.tts_status()
    warnings = [w for w in (stt["warning"], llm["warning"], tts["warning"]) if w]
    return {"status": "ok", "ai_mode": settings.ai_mode, "mock": settings.mock, "stt": stt, "llm": llm, "tts": tts,
            "warnings": warnings, "languages": list(LANGS),
            "keys_set": {"SARVAM_API_KEY": bool(settings.sarvam_api_key), "WISPR_API_KEY": bool(settings.wispr_api_key),
                         "LLM_API_KEY": bool(settings.llm_api_key)}}


@app.get("/api/form")
def get_form() -> dict[str, Any]:
    return public_form()


# ------------------------------------------------------------------ official form PDF (questionnaire source)
def _form_view(form: dict[str, Any], report: dict[str, Any], uploaded: bool,
               layout: dict[str, Any] | None = None) -> dict[str, Any]:
    """What was read from a form PDF, for the supervisor: questions, options, scores, pages, conditions."""
    from .forms import describe_condition

    secs = {s["id"]: s["title"]["en"] for s in form["sections"]}
    by_id = {f["id"]: f for f in form["fields"]}
    layout = layout or {}
    return {
        "version": form["version"], "title": form["title"], "short_title": form.get("short_title", {}),
        "source": form.get("source", {}), "uploaded": uploaded, "scoring": form.get("scoring", {}),
        "rules": form.get("rules", {}), "summary": report.get("summary"), "pages": report.get("pages", []),
        "warnings": report.get("warnings", []),
        "questions": [{"id": f["id"], "section": secs.get(f["section"], f["section"]), "type": f["type"],
                       "kind": f.get("kind"), "label": f["label"]["en"], "labels": f["label"],
                       "prompt": f.get("prompts", {}), "required": bool(f.get("required")),
                       "excluded": bool(f.get("excluded")), "scored": bool(f.get("scored")),
                       "fillable": layout.get(f["id"], {}).get("kind") == "widget",
                       "page": f.get("pdf", {}).get("page", -1) + 1, "generated": bool(f.get("generated")),
                       "options": [{"value": o["value"], "label": o["label"]["en"], "labels": o["label"],
                                    "score": o.get("score"), "on_pdf": o.get("on_pdf", True)}
                                   for o in f.get("options", [])] if f["type"] in ("choice", "multi") or f.get("scored") else [],
                       "applies_if": f.get("applies_if"),
                       "applies_text": {lang: describe_condition(f.get("applies_if"), lang, by_id) for lang in LANGS}
                       if f.get("applies_if") else None}
                      for f in form["fields"]],
    }


def _form_info() -> dict[str, Any]:
    report_path = active_dir() / "report.json"
    report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.exists() else {}
    return _form_view(load_form(), report, active_dir() != FORMS_DIR / "active", load_layout())


def _draft_info() -> dict[str, Any]:
    from .pdfform.store import read_draft

    draft = read_draft()
    if not draft:
        raise HTTPException(status_code=404, detail="No draft form")
    form, layout, report = draft
    return {**_form_view(form, report, True, layout), "draft": True}


@app.get("/api/forms/official")
def official_form(user: User = Depends(current_user)) -> dict[str, Any]:
    """What the app read from the official PDF: questions, options, scores, pages."""
    return _form_info()


@app.post("/api/forms/official")
async def upload_official_form(request: Request, user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    """Upload a form PDF (raw application/pdf body). It is read into a *draft* questionnaire: the supervisor reviews
    and edits it, then publishes it (POST /api/forms/draft/publish); only then do new interviews ask its questions
    and fill this PDF. The active form is unchanged until then."""
    from .pdfform.store import FormPdfError, ingest
    from .pdfform.translate import sarvam_translator

    data = await request.body()
    name = (request.headers.get("x-filename") or "form.pdf").replace("/", "_")[:120]
    try:
        report = await run_in_threadpool(ingest, data, name, None, sarvam_translator())
    except FormPdfError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    with get_db() as db:
        audit(db, "form_upload", user.id, None, filename=name, sha256=report["source"]["sha256"],
              questions=report["summary"]["questions"])
    return {**_draft_info(), "report": report}


@app.get("/api/forms/draft")
def get_form_draft(user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    return _draft_info()


class DraftFieldIn(BaseModel):
    label: dict[str, str] | None = None
    prompts: dict[str, str] | None = None
    type: str | None = None
    kind: str | None = None
    required: bool | None = None
    include: bool | None = None
    options: list[dict[str, Any]] | None = None


@app.patch("/api/forms/draft/fields/{field_id}")
def edit_form_draft(field_id: str, body: DraftFieldIn, user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    """Edit one question of the draft: label, spoken prompts, type, kind, required, options, include / exclude."""
    from .pdfform.store import FormPdfError, edit_draft_field

    try:
        edit_draft_field(field_id, body.model_dump(exclude_none=True))
    except FormPdfError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    with get_db() as db:
        audit(db, "form_draft_edit", user.id, None, field=field_id, keys=sorted(body.model_dump(exclude_none=True)))
    return _draft_info()


@app.post("/api/forms/draft/publish")
def publish_form_draft(user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    """The reviewed draft becomes the active form: new interviews ask its questions and fill its PDF."""
    from .pdfform.store import FormPdfError, publish_draft

    try:
        report = publish_draft()
    except FormPdfError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    info = _form_info()
    with get_db() as db:
        audit(db, "form_publish", user.id, None, sha256=(report.get("source") or {}).get("sha256"),
              questions=len(info["questions"]))
    return info


@app.delete("/api/forms/draft")
def discard_form_draft(user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    from .pdfform.store import discard_draft

    discard_draft()
    with get_db() as db:
        audit(db, "form_draft_discard", user.id, None)
    return _form_info()


@app.delete("/api/forms/official")
def reset_official_form(user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    from .pdfform.store import reset_to_bundled

    reset_to_bundled()
    with get_db() as db:
        audit(db, "form_reset", user.id, None)
    return _form_info()


@app.get("/api/forms/official/{kind}.pdf")
def official_form_pdf(kind: str, request: Request, token: str | None = Query(default=None)) -> Response:
    """template = the PDF as uploaded; sample = filled with a synthetic record; overlay = every detected answer
    place drawn on it; grid = coordinate grid (calibration)."""
    auth = (request.headers.get("authorization") or "").removeprefix("Bearer ").strip()
    if not user_from_token(token or auth):
        raise HTTPException(status_code=401, detail="Not logged in")
    if kind == "template":
        data = (active_dir() / "template.pdf").read_bytes()
    elif kind == "sample":
        from .pdfform.fill import render_record as fill, sample_answers

        data = fill(sample_answers(), {"record_id": "SAMPLE", "confirmed_by": "(synthetic sample data)"})
    elif kind in ("overlay", "grid"):
        from .pdfform import debug

        data = debug.overlay() if kind == "overlay" else debug.grid()
    else:
        raise HTTPException(status_code=404, detail="Unknown PDF")
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{load_form().get('form_id', 'form')}-{kind}.pdf"', "Cache-Control": "no-store"})


@app.get("/api/i18n/{lang}")
def get_phrases(lang: str) -> dict[str, str]:
    return phrases(lang)


@app.get("/api/mock/fixtures")
def mock_fixtures() -> dict[str, Any]:
    return json.loads((FORMS_DIR / "mock_fixtures.json").read_text(encoding="utf-8"))


# ------------------------------------------------------------------ auth
class LoginIn(BaseModel):
    username: str
    password: str


@app.post("/api/auth/login")
def login(body: LoginIn) -> dict[str, Any]:
    """Login ID + password only (not the email address). 5 wrong passwords in 15 min lock that ID for 15 min."""
    login_id = body.username.strip().lower()
    fails = [t for t in _login_fails.get(login_id, []) if t > time.time() - 900]
    _login_fails[login_id] = fails
    if len(fails) >= 5:
        raise HTTPException(status_code=429, detail={"code": "login_locked", "wait": int(fails[0] + 900 - time.time())})
    with get_db() as db:
        user = db.scalar(select(User).where(User.username == login_id))
        if not user or not verify_password(body.password, user.password_hash):
            fails.append(time.time())
            audit(db, "login_failed", None, username=login_id[:64])
            raise HTTPException(status_code=401, detail="Wrong username or password")
        _login_fails.pop(login_id, None)
        audit(db, "login", user.id)
        return {"token": make_token(user), "user": user_public(user)}


_login_fails: dict[str, list[float]] = {}
_otp_ip: dict[str, list[float]] = {}


# ------------------------------------------------------------------ sign-up / forgotten password (email OTP)
class OtpIn(BaseModel):
    email: str
    purpose: str  # signup | reset


class OtpVerifyIn(OtpIn):
    code: str


class SignupIn(BaseModel):
    ticket: str
    login_id: str
    password: str
    confirm: str


class ResetIn(BaseModel):
    ticket: str
    password: str
    confirm: str


@app.exception_handler(accounts.AccountError)
async def account_error(request: Request, exc: accounts.AccountError) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content={"detail": {"code": exc.code, **exc.info}})


@app.post("/api/auth/otp")
def auth_otp(body: OtpIn, request: Request) -> dict[str, Any]:
    ip = request.client.host if request.client else "?"
    hits = [t for t in _otp_ip.get(ip, []) if t > time.time() - 3600]
    if len(hits) >= int(os.environ.get("OTP_MAX_PER_IP_HOUR", "30")):
        raise accounts.AccountError("otp_too_many", 429)
    _otp_ip[ip] = hits + [time.time()]
    with get_db() as db:
        out = accounts.request_otp(db, body.email, body.purpose)
        audit(db, "otp_requested", None, purpose=body.purpose, email=out["email"])
    return out


@app.post("/api/auth/otp/verify")
def auth_otp_verify(body: OtpVerifyIn) -> dict[str, Any]:
    with get_db() as db:
        return {"ticket": accounts.verify_otp(db, body.email, body.purpose, body.code)}


@app.post("/api/auth/signup")
def auth_signup(body: SignupIn) -> dict[str, Any]:
    with get_db() as db:
        user = accounts.signup(db, body.ticket, body.login_id, body.password, body.confirm)
        audit(db, "signup", user.id)
        return {"ok": True, "login_id": user.username}


@app.post("/api/auth/password-reset")
def auth_password_reset(body: ResetIn) -> dict[str, Any]:
    with get_db() as db:
        user = accounts.reset_password(db, body.ticket, body.password, body.confirm)
        audit(db, "password_reset", user.id)
        return {"ok": True}


# ------------------------------------------------------------------ supervisor: ASHA email addresses
class AshaEmailIn(BaseModel):
    email: str
    full_name: str
    village: str | None = None
    phc: str | None = None
    sub_centre: str | None = None


def _email_row(e: AshaEmail, users: dict[int, str]) -> dict[str, Any]:
    return {"id": e.id, "email": e.email, "full_name": e.full_name, "profile": e.profile or {},
            "login_id": users.get(e.user_id) if e.user_id else None, "registered": bool(e.user_id),
            "created_at": e.created_at.isoformat() if e.created_at else None}


@app.get("/api/asha-emails")
def list_asha_emails(user: User = Depends(require_role("supervisor"))) -> list[dict[str, Any]]:
    with get_db() as db:
        users = {u.id: u.username for u in db.scalars(select(User)).all()}
        return [_email_row(e, users) for e in db.scalars(select(AshaEmail).order_by(AshaEmail.id.desc())).all()]


@app.post("/api/asha-emails", status_code=201)
def add_asha_email(body: AshaEmailIn, user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    email = accounts.normalize_email(body.email)
    name = body.full_name.strip()
    if not 2 <= len(name) <= 120:
        raise accounts.AccountError("name_invalid")
    profile = {k: v.strip() for k, v in {"village": body.village, "phc": body.phc, "sub_centre": body.sub_centre}.items()
               if v and v.strip()}
    with get_db() as db:
        if db.scalar(select(AshaEmail).where(AshaEmail.email == email)):
            raise accounts.AccountError("email_exists", 409)
        e = AshaEmail(email=email, full_name=name, profile=profile, invited_by=user.id)
        db.add(e)
        db.commit()
        audit(db, "asha_email_added", user.id, email=accounts.masked(email))
        return _email_row(e, {})


@app.delete("/api/asha-emails/{entry_id}", status_code=204)
def remove_asha_email(entry_id: int, user: User = Depends(require_role("supervisor"))) -> Response:
    with get_db() as db:
        e = db.get(AshaEmail, entry_id)
        if not e:
            raise HTTPException(status_code=404, detail="Not found")
        if e.user_id:
            raise accounts.AccountError("email_has_account", 409)  # an ASHA with an account is not removed here
        db.delete(e)
        db.commit()
        audit(db, "asha_email_removed", user.id, email=accounts.masked(e.email))
    return Response(status_code=204)


@app.get("/api/auth/me")
def me(user: User = Depends(current_user)) -> dict[str, Any]:
    return user_public(user)


# ------------------------------------------------------------------ sessions / records
class SessionIn(BaseModel):
    lang: str = "mr"


@app.post("/api/sessions")
def create_session(body: SessionIn, user: User = Depends(require_role("asha"))) -> dict[str, Any]:
    with get_db() as db:
        rec = Record(created_by=user.id, language=body.lang if body.lang in LANGS else "mr")
        db.add(rec)
        db.commit()
        audit(db, "session_start", user.id, rec.id, lang=rec.language, stt=providers.stt_status()["active"])
        return {"record_id": rec.id, "ws_path": f"/ws/session/{rec.id}", "stt": providers.stt_status(),
                "tts": providers.tts_status(), "mock": settings.mock}


def _load_record(record_id: str, user: User) -> Record:
    with get_db() as db:
        rec = db.get(Record, record_id)
        if not rec:
            raise HTTPException(status_code=404, detail="Record not found")
        if user.role != "supervisor" and rec.created_by != user.id:
            raise HTTPException(status_code=403, detail="Not your record")
        return rec


def record_view(rec: Record, lang: str | None = None) -> dict[str, Any]:
    lang = lang or rec.language
    answers = rec.answers or {}
    form = load_form()["by_id"]
    with get_db() as db:
        transcripts = db.scalars(select(Transcript).where(Transcript.record_id == rec.id).order_by(Transcript.id)).all()
        extracted = db.scalars(select(ExtractedAnswer).where(ExtractedAnswer.record_id == rec.id)
                               .order_by(ExtractedAnswer.id)).all()
    last_extracted = {e.field_id: {"value": e.value, "confidence": e.confidence, "method": e.method} for e in extracted}
    items = []
    for f in applicable_fields(answers):
        meta = (rec.field_meta or {}).get(f["id"], {})
        items.append({"field_id": f["id"], "section": f["section"], "label": f["label"][lang], "type": f["type"],
                      "value": answers.get(f["id"]), "display": display_value(f, answers.get(f["id"]), lang),
                      "transcript": meta.get("transcript", ""), "confidence": meta.get("confidence"),
                      "status": meta.get("status", "pending"), "method": meta.get("method"),
                      "extracted": last_extracted.get(f["id"]), "sensitive": bool(f.get("sensitive")),
                      "options": [{"value": o["value"], "label": o["label"][lang]} for o in f.get("options", [])]})
    issues = validate_record(answers)
    reasons = {o["field_id"]: o["reason"] for o in review.open_items(answers, rec.field_meta or {})}
    for it in items:
        it["needs_look"] = reasons.get(it["field_id"])
        it["reviewed_by"] = (rec.field_meta or {}).get(it["field_id"], {}).get("reviewed_by")
    return {"id": rec.id, "status": rec.status, "locked": rec.locked, "language": rec.language, "answers": answers,
            "items": items, "issues": [i.model_dump() for i in issues], "flags": rec.flags or [],
            "warnings": [{**w.model_dump(), "message": phrase(lang, w.phrase) if w.phrase else w.message}
                         for w in warnings_for(answers)], "score": scoring.compute(answers),
            "created_at": rec.created_at.isoformat() if rec.created_at else None,
            "submitted_at": rec.submitted_at.isoformat() if rec.submitted_at else None,
            "transcripts": [{"text": t.text, "speaker": t.speaker, "field_id": t.field_id, "confidence": t.confidence}
                            for t in transcripts][-200:]}


@app.get("/api/records")
def list_records(flagged: bool = False, view: str | None = None,
                 user: User = Depends(current_user)) -> list[dict[str, Any]]:
    """view: "review" (answers still need a look; = flagged=true), "all" (no abandoned drafts) or "drafts"
    (started and abandoned more than a day ago)."""
    view = view or ("review" if flagged else "all")
    with get_db() as db:
        q = select(Record).order_by(Record.created_at.desc())
        if user.role != "supervisor":
            q = q.where(Record.created_by == user.id)
        recs = db.scalars(q).all()
        users = {u.id: u.full_name for u in db.scalars(select(User)).all()}
    out = []
    scored = load_form().get("scoring", {}).get("enabled", False)
    for r in recs:
        flags = list(r.flags or [])
        draft = review.is_draft(r.status, r.updated_at)
        to_review = len(review.open_items(r.answers or {}, r.field_meta or {})) if not draft else 0
        if (view == "drafts") != draft or (view == "review" and not to_review):
            continue
        out.append({"id": r.id, "status": r.status, "flags": flags, "name": display_name(r.answers or {}),
                    "asha": users.get(r.created_by), "score": scoring.compute(r.answers or {})["total"] if scored else None,
                    "created_at": r.created_at.isoformat() if r.created_at else None, "locked": r.locked,
                    "to_review": to_review, "draft": draft})
    return out


@app.get("/api/records/{record_id}")
def get_record(record_id: str, lang: str | None = None, user: User = Depends(current_user)) -> dict[str, Any]:
    return record_view(_load_record(record_id, user), lang)


class PatchIn(BaseModel):
    answers: dict[str, Any]
    lang: str | None = None


@app.patch("/api/records/{record_id}")
async def patch_record(record_id: str, body: PatchIn, user: User = Depends(require_role("asha"))) -> dict[str, Any]:
    rec = _load_record(record_id, user)
    if rec.locked:
        raise HTTPException(status_code=409, detail="Record is submitted and locked")
    form = load_form()["by_id"]
    errors = []
    with get_db() as db:
        rec = db.get(Record, record_id)
        answers = dict(rec.answers or {})
        meta = {k: dict(v) for k, v in (rec.field_meta or {}).items()}
        for fid, value in body.answers.items():
            if fid not in form or form[fid]["type"] == "derived":
                continue
            coerced, issues = validate_field(fid, value, {**answers})
            if issues and not (issues[0].code == "missing" and value in (None, "")):
                errors.extend(i.model_dump() for i in issues)
                continue
            if answers.get(fid) != coerced:
                db.add(Correction(record_id=rec.id, field_id=fid, old_value=answers.get(fid), new_value=coerced,
                                  user_id=user.id))
                answers[fid] = coerced
                meta.setdefault(fid, {})
                meta[fid].update(status="edited", confidence=1.0, method="manual", value=coerced)
        apply_rules(answers, meta)  # derived scores + drop answers whose condition no longer holds
        rec.answers, rec.field_meta = answers, meta
        db.commit()
        audit(db, "edit", user.id, rec.id, fields=list(body.answers.keys()), rejected=len(errors))
    sess = SESSIONS.get(record_id)
    if sess:
        sess.answers, sess.meta = dict(answers), meta
    view = record_view(_load_record(record_id, user), body.lang)
    view["patch_errors"] = errors
    return view


class ReviewIn(BaseModel):
    field_id: str
    action: str  # confirm | correct
    value: Any = None
    lang: str | None = None


@app.post("/api/records/{record_id}/review")
def review_answer(record_id: str, body: ReviewIn, user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    """Supervisor confirms an answer as heard, or corrects it. Allowed on submitted records; audited."""
    f = review.field(body.field_id)
    if not f or body.action not in ("confirm", "correct"):
        raise HTTPException(status_code=422, detail="Unknown question or action")
    with get_db() as db:
        rec = db.get(Record, record_id)
        if not rec:
            raise HTTPException(status_code=404, detail="Record not found")
        answers = dict(rec.answers or {})
        meta = {k: dict(v) for k, v in (rec.field_meta or {}).items()}
        if body.action == "confirm":
            if review._empty(answers.get(body.field_id)) and f.get("required"):
                raise HTTPException(status_code=422, detail="Nothing to confirm: enter the answer instead")
            review.mark_reviewed(meta, body.field_id, user.id, "confirm", answers.get(body.field_id))
        else:
            coerced, issues = validate_field(body.field_id, body.value, dict(answers))
            if issues:
                raise HTTPException(status_code=422, detail={"issues": [i.model_dump() for i in issues]})
            if answers.get(body.field_id) != coerced:
                db.add(Correction(record_id=rec.id, field_id=body.field_id, old_value=answers.get(body.field_id),
                                  new_value=coerced, user_id=user.id))
            answers[body.field_id] = coerced
            apply_rules(answers, meta)
            review.mark_reviewed(meta, body.field_id, user.id, "correct", coerced)
        rec.answers, rec.field_meta = answers, meta
        db.commit()
        audit(db, f"review_{body.action}", user.id, rec.id, field=body.field_id)
    sess = SESSIONS.get(record_id)
    if sess:
        sess.answers, sess.meta = dict(answers), meta
    return record_view(_load_record(record_id, user), body.lang)


@app.delete("/api/records/{record_id}", status_code=204)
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


@app.post("/api/records/{record_id}/submit")
def submit_record(record_id: str, user: User = Depends(require_role("asha"))) -> dict[str, Any]:
    rec = _load_record(record_id, user)
    if rec.locked:
        raise HTTPException(status_code=409, detail="Already submitted")
    issues = validate_record(rec.answers or {})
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
        audit(db, "submit", user.id, rec.id, score=scoring.compute(rec.answers)["total"])
    SESSIONS.pop(record_id, None)
    return record_view(_load_record(record_id, user))


@app.get("/api/records/{record_id}/pdf")
def record_pdf(record_id: str, request: Request, token: str | None = Query(default=None),
               lang: str | None = None) -> Response:
    # <iframe> can't send an Authorization header, so the token may come as a query param.
    auth = (request.headers.get("authorization") or "").removeprefix("Bearer ").strip()
    user = user_from_token(token or auth)
    if not user:
        raise HTTPException(status_code=401, detail="Not logged in")
    rec = _load_record(record_id, user)
    pdf = _filled_pdf(rec, lang)
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{load_form().get('form_id', 'form')}-{rec.id[:8]}.pdf"', "Cache-Control": "no-store"})


@app.post("/api/records/{record_id}/audio")
async def upload_audio(record_id: str, request: Request, user: User = Depends(require_role("asha"))) -> dict[str, Any]:
    """Offline drafts: the browser keeps PCM audio in IndexedDB and uploads it here when back online."""
    _load_record(record_id, user)
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    data = await request.body()
    path = AUDIO_DIR / f"{record_id}-{int(datetime.now().timestamp())}.pcm"
    path.write_bytes(data)
    with get_db() as db:
        audit(db, "save", user.id, record_id, audio_bytes=len(data))
    return {"stored": len(data)}


@app.get("/api/tts")
async def tts(text: str, lang: str = "mr", if_none_match: str | None = Header(default=None),
              user: User = Depends(current_user)) -> Response:
    """Spoken question audio (logged-in users only). Fixed questionnaire sentences come from the pre-generated
    cache (see ttscache); anything else is synthesised live and never stored."""
    if providers.tts_status()["active"] != "sarvam":
        raise HTTPException(status_code=404, detail="Server TTS not enabled; use browser speechSynthesis")
    key = ttscache.cache_key(text, lang) if ttscache.enabled() and ttscache.is_fixed(text, lang) else None
    if key and if_none_match and if_none_match.strip('W/"') == key:
        return Response(status_code=304, headers={"ETag": f'"{key}"', "Cache-Control": "private, no-cache"})
    try:
        audio, status, key = await ttscache.speech(text, lang, providers.make_tts())
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"TTS failed: {type(e).__name__}")
    if not audio:
        raise HTTPException(status_code=502, detail="TTS returned no audio")
    # fixed sentences: the browser may keep them (private) and revalidate by hash; live speech is never cached
    headers = ({"ETag": f'"{key}"', "Cache-Control": "private, no-cache", "X-TTS-Cache": status} if key
               else {"Cache-Control": "no-store", "X-TTS-Cache": status})
    return Response(audio, media_type="audio/wav", headers=headers)


_csp_log = logging.getLogger("JanVaani.csp")
_csp_seen: dict[str, float] = {}


def _origin_only(uri: Any) -> str:
    """'https://x.y/path?token=..' -> 'https://x.y'; keywords like 'inline' / 'eval' stay as they are."""
    u = str(uri or "")[:300]
    if "://" not in u:
        return u.split("?")[0][:40]
    scheme, rest = u.split("://", 1)
    return f"{scheme}://{rest.split('/')[0].split('?')[0]}"


@app.get("/api/status/speech")
def speech_status(user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    """Supervisor screen: is speech recognition / the spoken voice working (e.g. Sarvam out of credits)?"""
    return speechstatus.snapshot({"stt": providers.stt_status()["active"] == "sarvam",
                                  "tts": providers.tts_status()["active"] == "sarvam"})


@app.get("/api/records/{record_id}/pages")
def record_pages(record_id: str, token: str | None = Query(default=None),
                 authorization: str | None = Header(default=None)) -> dict[str, Any]:
    """Pages of the filled form that carry answers (phones that cannot show a PDF inline show these as images)."""
    user = user_from_token(token or (authorization or "").removeprefix("Bearer ").strip())
    if not user:
        raise HTTPException(status_code=401, detail="Not logged in")
    _load_record(record_id, user)
    return {"pages": form_pages()}


@app.get("/api/records/{record_id}/pages/{page}.png")
def record_page_png(record_id: str, page: int, token: str | None = Query(default=None), lang: str | None = None,
                    authorization: str | None = Header(default=None)) -> Response:
    """One page of the filled official form as a PNG (same login rules as the PDF)."""
    user = user_from_token(token or (authorization or "").removeprefix("Bearer ").strip())
    if not user:
        raise HTTPException(status_code=401, detail="Not logged in")
    rec = _load_record(record_id, user)
    if page not in form_pages():
        raise HTTPException(status_code=404, detail="No such form page")
    import pymupdf

    pdf = _filled_pdf(rec, lang)
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        png = doc[page].get_pixmap(dpi=int(os.environ.get("FORM_PAGE_DPI", "110"))).tobytes("png")
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, no-store"})


def _filled_pdf(rec: Record, lang: str | None) -> bytes:
    with get_db() as db:
        creator = db.get(User, rec.created_by)
    meta = {"record_id": rec.id[:8], "confirmed_by": creator.full_name if rec.locked and creator else "(not yet submitted)",
            "submitted_at": rec.submitted_at.strftime("%Y-%m-%d %H:%M UTC") if rec.submitted_at else ""}
    return render_record(rec.answers or {}, meta, lang or rec.language)


def form_pages() -> list[int]:
    """Zero-based page numbers of the official PDF that hold answer boxes (the covering letter is left out)."""
    return sorted({v["page"] for v in load_layout().values() if isinstance(v, dict) and isinstance(v.get("page"), int)})


@app.post("/api/csp-report", status_code=204)
async def csp_report(request: Request) -> Response:
    """Content-Security-Policy violation reports from the browser. Logged without paths, queries (tokens) or
    sample code; identical reports are logged at most once a minute."""
    body = await request.body()
    if len(body) > 16_384:
        return Response(status_code=413)
    try:
        data = json.loads(body or b"{}")
    except ValueError:
        return Response(status_code=204)
    reports = data if isinstance(data, list) else [data]
    for item in reports[:10]:
        r = item.get("csp-report") or item.get("body") or item if isinstance(item, dict) else {}
        directive = str(r.get("effective-directive") or r.get("effectiveDirective") or r.get("violated-directive") or "?")[:60]
        blocked = _origin_only(r.get("blocked-uri") or r.get("blockedURL"))
        page = urlparse(str(r.get("document-uri") or r.get("documentURL") or "")).path[:80]
        key = f"{directive}|{blocked}|{page}"
        now = time.time()
        if now - _csp_seen.get(key, 0) > 60:
            _csp_seen[key] = now
            _csp_log.warning("csp violation directive=%s blocked=%s page=%s disposition=%s", directive, blocked, page,
                             str(r.get("disposition") or "")[:12])
    return Response(status_code=204)


@app.get("/api/audit")
def audit_list(user: User = Depends(require_role("supervisor"))) -> list[dict[str, Any]]:
    with get_db() as db:
        rows = db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(200)).all()
        return [{"id": r.id, "user_id": r.user_id, "action": r.action, "record_id": r.record_id, "detail": r.detail,
                 "created_at": r.created_at.isoformat()} for r in rows]


# ------------------------------------------------------------------ websocket
@app.websocket("/ws/session/{record_id}")
async def ws_session(ws: WebSocket, record_id: str, token: str = "", lang: str = "mr", conv: str = "auto",
                     mode: str = "manual", resume: str = "") -> None:
    await ws.accept()
    if not token:  # the browser authenticates with a first {"type": "auth"} message: no token in URLs or logs
        try:
            first = await asyncio.wait_for(ws.receive_text(), timeout=float(os.environ.get("WS_AUTH_TIMEOUT_S", "10")))
            data = json.loads(first)
            token = str(data.get("token") or "") if data.get("type") == "auth" else ""
        except Exception:  # noqa: BLE001  timeout, binary frame, bad JSON, disconnect
            token = ""
    user = user_from_token(token)
    if not user:
        await ws.send_json({"type": "error", "message": "Not logged in"})
        await ws.close(code=4401)
        return
    try:
        rec = _load_record(record_id, user)
    except HTTPException as e:
        await ws.send_json({"type": "error", "message": e.detail})
        await ws.close(code=4403)
        return
    if rec.locked:
        await ws.send_json({"type": "error", "message": "Record already submitted"})
        await ws.close()
        return

    send_lock = asyncio.Lock()

    async def emit(event: dict[str, Any]) -> None:
        async with send_lock:
            try:
                await ws.send_json(event)
            except Exception:
                pass

    status = providers.stt_status()
    stt = providers.make_stt(status["active"])
    sess = InterviewSession(record_id, user, emit, stt, providers.make_llm(), lang, conv, mode)
    SESSIONS[record_id] = sess
    LIVE.add(record_id)
    await emit({"type": "session", "record_id": record_id, "stt": status, "llm": providers.llm_status(),
                "tts": providers.tts_status(), "mock": settings.mock, "audio_gate": audiogate.config()})
    if status["warning"]:
        await emit({"type": "provider_warning", "message": status["warning"]})
    try:
        await stt.start(sess.stt_language(), sess.on_stt)
    except Exception as e:  # real STT unreachable -> tell the browser to use its own STT, then manual entry
        log.warning("STT start failed: %s", e)
        await emit({"type": "stt_error", "message": f"{stt.name} STT unavailable ({type(e).__name__}); "
                                                     "falling back to browser speech recognition", "fallback": "browser"})
        stt = providers.make_stt("browser")
        sess.stt = stt
        await stt.start(sess.stt_language(), sess.on_stt)
    if resume == "1":  # reconnecting to continue an interview that was stopped for review
        await sess.resume()
    await sess.start()
    meter = audiogate.Meter(record_id)

    try:
        while True:
            msg = await ws.receive()
            stt = sess.stt  # the session may have reconnected STT in a new language
            if msg.get("type") == "websocket.disconnect":
                break
            if msg.get("bytes") is not None:
                if stt.accepts_audio:
                    meter.add_audio(len(msg["bytes"]))
                    try:
                        await stt.send_audio(msg["bytes"])
                    except Exception as e:  # a provider failure must never end the interview
                        if not getattr(sess, "_stt_failed", False):
                            log.warning("stt send failed (%s); switching the browser to its own recognition",
                                        type(e).__name__)
                            await sess.on_stt({"kind": "error", "text": type(e).__name__, "provider": stt.name})
                continue
            data = json.loads(msg.get("text") or "{}")
            kind = data.get("type")
            if kind in ("utterance", "browser_transcript"):
                if kind == "browser_transcript" and stt.name != "browser":
                    stt = providers.make_stt("browser")  # client fell back to Web Speech
                    sess.stt = stt
                    await stt.start(sess.stt_language(), sess.on_stt)
                await stt.send_text(data.get("text", ""), data.get("confidence"), data.get("final", True))
            elif kind == "speech_end":
                await stt.speech_end()
            elif kind == "manual":
                await sess.manual(data["field_id"], data.get("value"))
            elif kind == "skip":
                await sess.skip(data["field_id"])
            elif kind == "goto":
                await sess.goto(data["field_id"])
            elif kind in ("conv_lang", "lang"):  # conversation language: auto | mr | hi | en
                await sess.set_conv_mode(data.get("mode") or data.get("lang", "auto"))
            elif kind == "mode":  # manual (listen to ASHA <-> family) | auto (JanVaani asks)
                await sess.set_interview_mode(data.get("mode", "manual"))
            elif kind == "relabel":  # ASHA corrects who said an utterance
                await sess.relabel(int(data["transcript_id"]), data.get("speaker", "family"))
            elif kind == "pause":  # Stop pressed: freeze immediately (the dialog then offers Review now / Continue)
                await sess.pause()
            elif kind == "unpause":  # Continue
                await sess.unpause()
            elif kind == "resume":  # Resume after Stop / review: continue where the interview stopped
                if await sess.resume():
                    await sess.start()
            elif kind == "finish":  # Stop: {"force": true} = "Review now" (mark unanswered for review, no re-asks)
                await sess.finish(force=bool(data.get("force")))
            elif kind == "ping":
                await emit({"type": "pong"})
            elif kind == "audio_meter":  # seconds captured vs sent by the browser's silence filter (no content)
                meter.add_report(data)
    except WebSocketDisconnect:
        pass
    except Exception as e:
        log.exception("session error")
        await emit({"type": "error", "message": f"Session error: {type(e).__name__}"})
    finally:
        LIVE.discard(record_id)
        meter.log()
        await sess.stt.stop()
        sess.save()
        with get_db() as db:
            audit(db, "save", user.id, record_id, phase=sess.phase)
