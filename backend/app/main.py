"""JanVaani API: FastAPI + WebSocket session endpoint."""
from __future__ import annotations

import asyncio
import copy
import hmac
import io
import json
import logging
import os
import time
import wave
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlencode, urlparse

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from . import accounts, audiogate, bodylimit, google_auth, providers, review, scoring, speechstatus, ttscache, webform
from .auth import current_user, make_token, require_role, user_from_token, user_public
from .config import settings
from .db import (AshaEmail, AuditLog, ConfirmedAnswer, Correction, ExtractedAnswer, Record, Transcript, User, audit, get_db,
                 init_db, verify_password)
from .forms import (COMPUTED, FORMS_DIR, LANGS, FormSpec, applicable_fields, apply_rules, default_form, form_scope, load_layout,
                    phrase, phrases, public_form)
from .forms import get_form as form_at
from .forms import registry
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
SESSIONS: dict[str, InterviewSession] = {}  # interviews with an open connection: edits made meanwhile reach them
LIVE: dict[str, int] = {}  # record id -> open connections now (an ASHA's device; a reconnect briefly makes two)
AUDIO_DIR = Path(settings.database_url.removeprefix("sqlite:///")).parent / "audio" if settings.database_url.startswith("sqlite:///") else Path("data/audio")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    form = default_form()  # generated from the official PDF (python -m app.pdfform ingest)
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


def _audit(action: str, user_id: int | None, record_id: str | None = None, **detail: Any) -> None:
    """One audit line in its own database session (for async routes: call it through run_in_threadpool)."""
    with get_db() as db:
        audit(db, action, user_id, record_id, **detail)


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
def get_form(form_id: str | None = None, version: int | None = None, record_id: str | None = None,
             authorization: str | None = Header(default=None)) -> dict[str, Any]:
    """The questionnaire an interview screen shows: a record's own version (record_id, login needed), a published
    form (its latest version, or a given one) or, without parameters, the default form."""
    if record_id:
        user = user_from_token((authorization or "").removeprefix("Bearer ").strip())
        if not user:
            raise HTTPException(status_code=401, detail="Not logged in")
        _, form = _load_record(record_id, user)
        return public_form(form)
    if form_id:
        with get_db() as db:
            try:
                v = registry.get_version(db, form_id, version) if version else registry.latest_published(db, form_id)
            except registry.RegistryError:
                v = None
            if v is None or v.status == "draft":
                raise HTTPException(status_code=404, detail="No published form with that id")
            return public_form(form_at(registry.dir_of(v)))
    return public_form(default_form())


# ------------------------------------------------------------------ form library (PDF -> questionnaire)
def _form_view(form: dict[str, Any], report: dict[str, Any], uploaded: bool,
               layout: dict[str, Any] | None = None) -> dict[str, Any]:
    """What was read from a form PDF, for the supervisor: questions, options, scores, pages, conditions, groups.
    `form` is the stored questionnaire: a household block's questions appear once (as the template)."""
    from .forms import describe_condition

    secs = {s["id"]: s["title"]["en"] for s in form["sections"]}
    by_id = {f["id"]: f for f in form["fields"]}
    layout = layout or {}

    from .pdfform import localize

    form = localize.ensure_source(form)

    def untranslated(texts: dict[str, str] | None) -> list[str]:
        return localize.missing_langs(texts, form)

    def machine_langs(*texts: dict[str, str] | None) -> list[str]:
        return sorted({lang for t in texts if t for lang in LANGS if localize.is_machine(form, t, lang)})

    questions = [{"id": f["id"], "section": secs.get(f["section"], f["section"]), "type": f["type"],
                  "machine": machine_langs(f["label"], f.get("prompts")),
                  "kind": f.get("kind"), "label": f["label"]["en"], "labels": f["label"],
                  "prompt": f.get("prompts", {}), "required": bool(f.get("required")),
                  "excluded": bool(f.get("excluded")), "scored": bool(f.get("scored")),
                  "group": f.get("group"), "confidence": f.get("confidence"), "needs_review": bool(f.get("needs_review")),
                  "fillable": layout.get(f["id"], {}).get("kind") == "widget",
                  "page": f.get("pdf", {}).get("page", -1) + 1, "generated": bool(f.get("generated")),
                  "added": bool(f.get("added")),
                  "untranslated": sorted(set(untranslated(f["label"]) + untranslated(f.get("prompts")))),
                  "options": [{"value": o["value"], "label": o["label"]["en"], "labels": o["label"],
                               "score": o.get("score"), "on_pdf": o.get("on_pdf", True), "code": o.get("code")}
                              for o in f.get("options", [])] if f["type"] in ("choice", "multi") or f.get("scored") else [],
                  "applies_if": f.get("applies_if"),
                  "applies_text": {lang: describe_condition(f.get("applies_if"), lang, by_id) for lang in LANGS}
                  if f.get("applies_if") else None}
                 for f in form["fields"]]
    return {
        "version": form["version"], "title": form["title"], "short_title": form.get("short_title", {}),
        "source": form.get("source", {}), "uploaded": uploaded, "scoring": form.get("scoring", {}),
        "rules": form.get("rules", {}), "summary": report.get("summary"), "pages": report.get("pages", []),
        "warnings": report.get("warnings", []), "groups": form.get("groups", []), "questions": questions,
        "untranslated": sum(1 for q in questions if q["untranslated"] and not q["excluded"]),
        "source_lang": form["source_lang"], "deva_lang": form["deva_lang"],
    }


def _version_row(v: Any) -> dict[str, Any]:
    return {"form_id": v.form_id, "version": v.version, "status": v.status, "builtin": v.builtin,
            "filename": v.filename, "question_count": v.question_count,
            "created_at": v.created_at.isoformat() if v.created_at else None,
            "published_at": v.published_at.isoformat() if v.published_at else None}


def _version_view(v: Any) -> dict[str, Any]:
    from .pdfform.store import read_draft

    got = read_draft(registry.dir_of(v))
    if not got:
        raise HTTPException(status_code=404, detail="The files of this form version are missing")
    form, layout, report = got
    return {**_form_view(form, report, not v.builtin, layout), **_version_row(v), "draft": v.status == "draft",
            "library_version": v.version}


def _version_or_404(db: Any, form_id: str, version: int) -> Any:
    try:
        return registry.get_version(db, form_id, version)
    except registry.RegistryError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


def _draft_or_422(db: Any, form_id: str, version: int) -> Any:
    v = _version_or_404(db, form_id, version)
    if v.status != "draft":
        raise HTTPException(status_code=422, detail="A published form cannot be changed: make a new draft of it first")
    return v


@app.get("/api/forms")
def list_forms(user: User = Depends(current_user)) -> list[dict[str, Any]]:
    """Forms an interview can be started on (every active form's latest published version). Supervisors also get
    archived forms, drafts and the version history."""
    from .db import FormDef, FormVersion

    with get_db() as db:
        out = []
        for f, v in registry.published(db, include_archived=user.role == "supervisor"):
            form = form_at(registry.dir_of(v))
            out.append({"form_id": f.id, "version": v.version, "title": form.get("title", f.title),
                        "short_title": form.get("short_title") or form.get("title", f.title), "status": f.status,
                        "question_count": v.question_count, "builtin": v.builtin,
                        "groups": [{"id": g["id"], "max": g.get("max")} for g in form.get("groups", [])],
                        "default": f.id == registry.BUILTIN_ID})
        if user.role != "supervisor":
            return [x for x in out if x["status"] == "active"]
        for x in out:
            x["versions"] = [_version_row(v) for v in db.scalars(select(FormVersion).where(
                FormVersion.form_id == x["form_id"]).order_by(FormVersion.version.desc()))]
        listed = {x["form_id"] for x in out}
        for f in db.scalars(select(FormDef).order_by(FormDef.created_at)):  # forms with only a draft so far
            if f.id not in listed:
                versions = list(db.scalars(select(FormVersion).where(FormVersion.form_id == f.id)
                                           .order_by(FormVersion.version.desc())))
                if versions:
                    out.append({"form_id": f.id, "version": None, "title": f.title, "short_title": f.title,
                                "status": f.status, "question_count": versions[0].question_count, "builtin": False,
                                "groups": [], "default": False, "versions": [_version_row(v) for v in versions]})
        return out


@app.post("/api/forms")
async def upload_form(request: Request, form_id: str | None = None,
                      user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    """Upload a form PDF (raw application/pdf body). It is read into a *draft* version: of `form_id` when given,
    else of the form its title names (new or existing). The supervisor reviews and edits it, then publishes it;
    interviews never see a draft. No external service is called: reading, OCR and translation run on this server."""
    from .pdfform.store import FormPdfError

    data = await bodylimit.read_body(request, bodylimit.PDF_MAX_BYTES)
    name = (request.headers.get("x-filename") or "form.pdf").replace("/", "_").replace("\\", "_")[:120]

    def work() -> Any:
        with get_db() as db:
            v = registry.create_from_upload(db, data, name, user.id, form_id)
            from .pdfform import localize

            localize.fill_from_memory(db, registry.dir_of(v), fresh=True)  # wording translated before is reused at once
            return v

    try:
        v = await run_in_threadpool(work)
    except (FormPdfError, registry.RegistryError) as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    with get_db() as db:
        v = registry.get_version(db, v.form_id, v.version)
        view = _version_view(v)
        audit(db, "form_upload", user.id, None, form_id=v.form_id, version=v.version, filename=name,
              sha256=v.sha256, questions=len(view["questions"]))
        return view


@app.get("/api/forms/{form_id}/versions/{version}")
def get_form_version(form_id: str, version: int, user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    with get_db() as db:
        return _version_view(_version_or_404(db, form_id, version))


class DraftFieldIn(BaseModel):
    label: dict[str, str] | None = None
    prompts: dict[str, str] | None = None
    type: str | None = None
    kind: str | None = None
    required: bool | None = None
    include: bool | None = None
    options: list[dict[str, Any]] | None = None


@app.patch("/api/forms/{form_id}/versions/{version}/fields/{field_id}")
def edit_form_field(form_id: str, version: int, field_id: str, body: DraftFieldIn,
                    user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    """Edit one question of a draft: label, spoken prompts (each language), type, kind, required, options,
    include / exclude. Wording typed in Marathi / Hindi is remembered for later forms (translation memory)."""
    from .pdfform import localize
    from .pdfform.store import FormPdfError, edit_draft_field

    patch = body.model_dump(exclude_none=True)
    with get_db() as db:
        v = _draft_or_422(db, form_id, version)
        try:
            f = edit_draft_field(registry.dir_of(v), field_id, patch)
        except FormPdfError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        localize.remember_field(db, registry.dir_of(v), f, patch, user.id)
        audit(db, "form_draft_edit", user.id, None, form_id=form_id, version=version, field=field_id, keys=sorted(patch))
        return _version_view(v)


class DraftFormIn(BaseModel):
    title: dict[str, str] | None = None
    short_title: dict[str, str] | None = None
    group_max: dict[str, int] | None = None  # household block id -> most members one interview may record
    source_lang: Literal["en", "hi", "mr"] | None = None  # the language the PDF is printed in


@app.patch("/api/forms/{form_id}/versions/{version}")
def edit_form_version(form_id: str, version: int, body: DraftFormIn,
                      user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    from .pdfform.store import FormPdfError, edit_draft_form

    with get_db() as db:
        v = _draft_or_422(db, form_id, version)
        patch = body.model_dump(exclude_none=True)
        try:
            if "source_lang" in patch:
                from .pdfform import localize

                localize.set_source(registry.dir_of(v), patch.pop("source_lang"))
            if patch:
                edit_draft_form(registry.dir_of(v), patch)
        except FormPdfError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        audit(db, "form_draft_edit", user.id, None, form_id=form_id, version=version, keys=sorted(body.model_dump(exclude_none=True)))
        return _version_view(v)


class NewFieldIn(BaseModel):
    label: dict[str, str]
    prompts: dict[str, str] | None = None
    type: str = "text"
    kind: str | None = None
    required: bool = False
    section: str | None = None  # an existing section id; default: "Additional questions" at the end
    options: list[dict[str, Any]] | None = None
    place: dict[str, Any] | None = None  # boxes drawn on the PDF: {page, rect, label_rect?, option_rects?}


@app.post("/api/forms/{form_id}/versions/{version}/fields")
def add_form_field(form_id: str, version: int, body: NewFieldIn,
                   user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    """Add a question the reader missed. It is asked like any other and printed on an "Additional questions" page
    at the end of the filled PDF (it has no place on the original)."""
    from .pdfform.store import FormPdfError, add_draft_field

    with get_db() as db:
        v = _draft_or_422(db, form_id, version)
        try:
            f = add_draft_field(registry.dir_of(v), body.model_dump(exclude_none=True))
        except FormPdfError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        audit(db, "form_draft_add", user.id, None, form_id=form_id, version=version, field=f["id"], type=f["type"])
        return {**_version_view(v), "added_id": f["id"]}


class PlaceIn(BaseModel):
    page: int
    rect: list[float] | None = None
    label_rect: list[float] | None = None
    option_rects: list[list[float] | None] | None = None


class BoxIn(BaseModel):
    rect: list[float]


def _supervisor_from(token: str | None, authorization: str | None) -> User:
    user = user_from_token(token or (authorization or "").removeprefix("Bearer ").strip())
    if not user:
        raise HTTPException(status_code=401, detail="Not logged in")
    if user.role != "supervisor":
        raise HTTPException(status_code=403, detail="Supervisors only")
    return user


@app.get("/api/forms/{form_id}/versions/{version}/pages")
def form_version_pages(form_id: str, version: int, user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    """The PDF's pages, where each question's answer goes, and printed text no question covers (possibly missed)."""
    from .pdfform import marker
    from .pdfform.store import FormPdfError

    with get_db() as db:
        d = registry.dir_of(_version_or_404(db, form_id, version))
    try:
        return {"pages": marker.pages(d), "boxes": marker.boxes(d), "missed": marker.missed(d)}
    except FormPdfError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


@app.get("/api/forms/{form_id}/versions/{version}/pages/{page}.png")
def form_version_page_png(form_id: str, version: int, page: int, dpi: int | None = None, token: str | None = Query(default=None),
                          authorization: str | None = Header(default=None)) -> Response:
    """One blank page of the form as a PNG, for marking boxes on it (an <img> cannot send a header: token query)."""
    from .pdfform import marker
    from .pdfform.store import FormPdfError

    _supervisor_from(token, authorization)
    with get_db() as db:
        d = registry.dir_of(_version_or_404(db, form_id, version))
    try:
        png = marker.page_png(d, page, dpi)
    except FormPdfError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, no-store"})


@app.post("/api/forms/{form_id}/versions/{version}/pages/{page}/read")
def form_version_read_box(form_id: str, version: int, page: int, body: BoxIn,
                          user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    """The printed words inside a drawn box (text layer, else OCR of that box), to pre-fill a question's label."""
    from .pdfform import marker
    from .pdfform.store import FormPdfError

    with get_db() as db:
        d = registry.dir_of(_version_or_404(db, form_id, version))
    try:
        return marker.read_box(d, page, body.rect)
    except FormPdfError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e


@app.put("/api/forms/{form_id}/versions/{version}/fields/{field_id}/place")
def place_form_field(form_id: str, version: int, field_id: str, body: PlaceIn,
                     user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    """Move or resize where a question's answer is written / circled on the PDF (drafts only)."""
    from .pdfform import marker
    from .pdfform.store import FormPdfError

    with get_db() as db:
        v = _draft_or_422(db, form_id, version)
        try:
            marker.set_place(registry.dir_of(v), field_id, body.model_dump(exclude_none=True)
                             | ({"option_rects": body.option_rects} if body.option_rects is not None else {}))
        except FormPdfError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        audit(db, "form_draft_place", user.id, None, form_id=form_id, version=version, field=field_id)
        return _version_view(v)


@app.get("/api/forms/{form_id}/versions/{version}/standards")
def form_standards(form_id: str, version: int, user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    """How the form's questions map to standards (roles, LOINC / SNOMED CT codes), with the choices for each."""
    from .export import standards

    with get_db() as db:
        d = registry.dir_of(_version_or_404(db, form_id, version))
    form = form_at(d)
    std = standards.standards_of({**form, "form_id": form_id})
    ids = list(dict.fromkeys(standards.template_id(f["id"]) for f in form["fields"]))
    by = {standards.template_id(f["id"]): f for f in form["fields"]}
    return {"health": std["health"], "fields": std["fields"], "roles": standards.ROLES,
            "sections": {k: v[0] for k, v in standards.SECTIONS.items()},
            "questions": [{"id": i, "label": by[i]["label"], "type": by[i]["type"],
                           "options": [{"value": o["value"], "label": o["label"]} for o in by[i].get("options", [])]}
                          for i in ids if by[i]["type"] not in ("auto",)]}


class StandardsIn(BaseModel):
    health: bool | None = None
    fields: dict[str, dict[str, Any] | None] | None = None


@app.put("/api/forms/{form_id}/versions/{version}/standards")
def set_form_standards(form_id: str, version: int, body: StandardsIn,
                       user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    """Map to standards (drafts only: a published version, and what its exports say, never changes)."""
    import json as _json

    from .export import standards
    from .forms import reload_form

    with get_db() as db:
        v = _draft_or_422(db, form_id, version)
        d = registry.dir_of(v)
        raw = _json.loads((d / "form.json").read_text(encoding="utf-8"))
        try:
            raw["standards"] = standards.check_mapping(raw, body.model_dump(exclude_none=True))
        except standards.MappingError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        (d / "form.json").write_text(_json.dumps(raw, ensure_ascii=False, indent=1), encoding="utf-8")
        reload_form()
        audit(db, "form_standards", user.id, None, form_id=form_id, version=version,
              fields=sorted((body.fields or {}).keys()), health=body.health)
    return form_standards(form_id, version, user)


@app.post("/api/forms/{form_id}/versions/{version}/translate")
def translate_form_version(form_id: str, version: int, user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    """One-time translation of the draft into the two languages it is not printed in (en / hi / mr): translation
    memory first, then the local IndicTrans2 models (any direction, on this server; nothing is sent to an external
    service). Machine text is marked for the supervisor to check before publishing."""
    from .pdfform import localize

    with get_db() as db:
        v = _draft_or_422(db, form_id, version)
        stats = localize.translate_draft(db, registry.dir_of(v))
        audit(db, "form_translate", user.id, None, form_id=form_id, version=version, **stats)
        return {**_version_view(v), "translation": stats}


@app.post("/api/forms/{form_id}/versions/{version}/publish")
def publish_form_version(form_id: str, version: int, user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    """The reviewed draft becomes the form's published version: new interviews on this form use it (interviews
    already started stay on their own version)."""
    from .pdfform.store import FormPdfError

    with get_db() as db:
        v = _draft_or_422(db, form_id, version)
        try:
            registry.publish(db, v, user.id)
        except (FormPdfError, registry.RegistryError) as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        view = _version_view(v)
        audit(db, "form_publish", user.id, None, form_id=form_id, version=version, sha256=v.sha256,
              questions=len(view["questions"]))
    from . import ttscache

    ttscache.warm_in_background(registry.dir_of(v))  # spoken questions synthesised once per published version
    return view


@app.delete("/api/forms/{form_id}/versions/{version}", status_code=204)
def discard_form_version(form_id: str, version: int, user: User = Depends(require_role("supervisor"))) -> Response:
    with get_db() as db:
        v = _draft_or_422(db, form_id, version)
        registry.discard(db, v)
        audit(db, "form_draft_discard", user.id, None, form_id=form_id, version=version)
    return Response(status_code=204)


@app.post("/api/forms/{form_id}/versions/{version}/edit")
def new_form_draft(form_id: str, version: int, user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    """Change a published form: a new draft version starts as a copy of this one."""
    with get_db() as db:
        _version_or_404(db, form_id, version)
        try:
            v = registry.new_draft_from(db, form_id, version, user.id)
        except registry.RegistryError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        audit(db, "form_draft_new", user.id, None, form_id=form_id, version=v.version, base=version)
        return _version_view(v)


class ArchiveIn(BaseModel):
    archived: bool


@app.post("/api/forms/{form_id}/archive")
def archive_form(form_id: str, body: ArchiveIn, user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    """Archived forms are hidden from field workers (records already made on them stay as they are)."""
    with get_db() as db:
        try:
            f = registry.set_archived(db, form_id, body.archived)
        except registry.RegistryError as e:
            raise HTTPException(status_code=404, detail=str(e)) from e
        audit(db, "form_archive" if body.archived else "form_unarchive", user.id, None, form_id=form_id)
        return {"form_id": f.id, "status": f.status}


@app.get("/api/forms/{form_id}/versions/{version}/{kind}.pdf")
def form_version_pdf(form_id: str, version: int, kind: str, request: Request,
                     token: str | None = Query(default=None)) -> Response:
    """template = the PDF as uploaded; sample = filled with a synthetic record; overlay = every detected answer
    place drawn on it; grid = coordinate grid (calibration)."""
    auth = (request.headers.get("authorization") or "").removeprefix("Bearer ").strip()
    if not user_from_token(token or auth):
        raise HTTPException(status_code=401, detail="Not logged in")
    with get_db() as db:
        v = _version_or_404(db, form_id, version)
    with form_scope(registry.dir_of(v)):
        if kind == "template":
            data = (registry.dir_of(v) / "template.pdf").read_bytes()
        elif kind == "sample":
            from .pdfform.fill import render_record as fill, sample_answers

            data = fill(sample_answers(), {"record_id": "SAMPLE", "confirmed_by": "(synthetic sample data)"})
        elif kind in ("overlay", "grid"):
            from .pdfform import debug

            data = debug.overlay() if kind == "overlay" else debug.grid()
        else:
            raise HTTPException(status_code=404, detail="Unknown PDF")
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{form_id}-v{version}-{kind}.pdf"',
                             "Cache-Control": "no-store"})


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


# ------------------------------------------------------------------ sign in with Google (ASHAs only; google_auth.py)
@app.get("/api/auth/providers")
def auth_providers() -> dict[str, Any]:
    return {"google": google_auth.enabled()}


def _google_back(**fragment: str) -> RedirectResponse:
    """Back to the app, with the outcome in the #fragment (never sent to any server)."""
    r = RedirectResponse("/#" + urlencode({f"google_{k}": v for k, v in fragment.items()}), status_code=302)
    r.delete_cookie(google_auth.COOKIE, path=google_auth.COOKIE_PATH)
    r.headers["Cache-Control"] = "no-store"
    return r


@app.get("/api/auth/google/start")
def google_start(request: Request) -> Response:
    try:
        url, flow = google_auth.start(request.headers.get("host"))
    except google_auth.GoogleError as e:
        return _google_back(error=e.code)
    r = RedirectResponse(url, status_code=302)
    r.set_cookie(google_auth.COOKIE, flow, max_age=google_auth.FLOW_TTL_S, path=google_auth.COOKIE_PATH, httponly=True,
                 secure=google_auth.redirect_uri(request.headers.get("host")).startswith("https://"), samesite="lax")
    r.headers["Cache-Control"] = "no-store"
    return r


@app.get("/api/auth/google/callback")
def google_callback(request: Request, code: str | None = Query(default=None, max_length=2048),
                    state: str | None = Query(default=None, max_length=256),
                    error: str | None = Query(default=None, max_length=256)) -> Response:
    flow = google_auth.flow_from_cookie(request.cookies.get(google_auth.COOKIE))
    if not flow:
        return _google_back(error="google_expired")
    if error:
        return _google_back(error="google_cancelled")
    if not code or not state or not hmac.compare_digest(state, flow["state"]):
        return _google_back(error="google_expired")
    try:
        who = google_auth.identity(code, flow)
        with get_db() as db:
            try:
                user, created = google_auth.user_for(db, who)
            except google_auth.GoogleError:
                audit(db, "google_login_denied", None, email=accounts.masked(who["email"]))
                raise
            if created:
                audit(db, "google_signup", user.id)
            return _google_back(code=google_auth.issue_code(user.id))
    except google_auth.GoogleError as e:
        return _google_back(error=e.code)


class GoogleCodeIn(BaseModel):
    code: str = Field(max_length=128)


@app.post("/api/auth/google/exchange")
def google_exchange(body: GoogleCodeIn) -> dict[str, Any]:
    uid = google_auth.redeem_code(body.code)
    with get_db() as db:
        user = db.get(User, uid) if uid else None
        if not user or user.role != "asha":
            raise HTTPException(status_code=401, detail={"code": "google_expired"})
        audit(db, "google_login", user.id)
        return {"token": make_token(user), "user": user_public(user)}


# ------------------------------------------------------------------ supervisor: ASHA email addresses
class AshaEmailIn(BaseModel):
    email: str
    full_name: str
    village: str | None = None
    phc: str | None = None
    sub_centre: str | None = None


def _email_row(e: AshaEmail, users: dict[int, str], google: set[int] | None = None) -> dict[str, Any]:
    return {"id": e.id, "email": e.email, "full_name": e.full_name, "profile": e.profile or {},
            "login_id": users.get(e.user_id) if e.user_id else None, "registered": bool(e.user_id),
            "google": bool(e.user_id and e.user_id in (google or set())),
            "created_at": e.created_at.isoformat() if e.created_at else None}


@app.get("/api/asha-emails")
def list_asha_emails(user: User = Depends(require_role("supervisor"))) -> list[dict[str, Any]]:
    with get_db() as db:
        everyone = db.scalars(select(User)).all()
        users = {u.id: u.username for u in everyone}
        google = {u.id for u in everyone if (u.profile or {}).get("google_sub")}
        return [_email_row(e, users, google) for e in db.scalars(select(AshaEmail).order_by(AshaEmail.id.desc())).all()]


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


# ------------------------------------------------------------------ browser extension: any web form
MAX_CLIP_BYTES = bodylimit.CLIP_MAX_BYTES
IST = timezone(timedelta(hours=5, minutes=30))


def _clip_seconds(wav: bytes) -> int | None:
    """Length of a WAV clip, rounded up to whole seconds as Sarvam bills it; None if it is not a readable WAV."""
    try:
        with wave.open(io.BytesIO(wav)) as w:
            return -(-w.getnframes() // w.getframerate())
    except (wave.Error, EOFError, ZeroDivisionError):
        return None


def _stt_used(user: User) -> int:
    """Seconds this user sent to Sarvam today (India time), kept on the user so restarts don't reset it."""
    usage = (user.profile or {}).get("stt_usage") or {}
    return int(usage.get("seconds", 0)) if usage.get("day") == datetime.now(IST).date().isoformat() else 0


def _stt_charge(user_id: int, seconds: int) -> None:
    with get_db() as db:
        u = db.get(User, user_id)
        if u:
            u.profile = {**(u.profile or {}), "stt_usage": {"day": datetime.now(IST).date().isoformat(),
                                                          "seconds": _stt_used(u) + seconds}}
            db.commit()


@app.post("/api/webform/transcribe")
async def webform_transcribe(request: Request, lang: str = Query(default="auto", pattern="^(auto|mr|hi|en)$"),
                             user: User = Depends(current_user)) -> dict[str, Any]:
    """A recorded clip (audio/wav) -> text with the server's speech provider. 503 stt_unavailable: no server STT
    configured (mock mode, no key) or the user's daily limit is used up, so the extension uses browser speech instead."""
    if providers.stt_status()["active"] != "sarvam":
        raise HTTPException(status_code=503, detail={"code": "stt_unavailable"})
    wav = await bodylimit.read_body(request, MAX_CLIP_BYTES)
    seconds = _clip_seconds(wav) if wav and wav.startswith(b"RIFF") else None
    if seconds is None:
        raise HTTPException(status_code=400, detail={"code": "bad_audio"})
    if _stt_used(user) + seconds > settings.webform_stt_daily_seconds:
        # shortcut: two clips sent at the same moment can both pass the check; fine for a cost guard, not exact billing
        log.info("webform stt: daily limit reached for user %s", user.id)
        raise HTTPException(status_code=503, detail={"code": "stt_quota"})  # 503: the extension uses browser speech
    from .providers.sarvam import transcribe_wav

    text = await transcribe_wav(settings.sarvam_api_key, wav, lang)
    if text is None:
        raise HTTPException(status_code=503, detail={"code": "stt_unavailable"})
    await run_in_threadpool(_stt_charge, user.id, seconds)
    log.info("webform stt: %d bytes audio -> %d chars", len(wav), len(text))  # never the words themselves
    return {"transcript": text}


@app.post("/api/webform/extract")
async def webform_extract(body: webform.WebFormIn, user: User = Depends(current_user)) -> dict[str, Any]:
    """Map one spoken transcript onto a form discovered on a web page. Nothing is stored except an audit line with
    counts; the page schema lives for this request only."""
    try:
        out = await asyncio.wait_for(webform.extract_form(body, providers.make_llm()), timeout=20)
    except asyncio.TimeoutError:
        out = await webform.extract_form(body, providers.mock.MockLLM())  # AI too slow: rules only
    await run_in_threadpool(_audit, "webform_extract", user.id, fields=len(body.fields), filled=len(out["results"]),
                            ai=out["ai"])
    return out


# ------------------------------------------------------------------ sessions / records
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


def _consent_doc(c: ConsentIn, user: User) -> dict[str, Any]:
    return {**c.model_dump(), "recorded_at": datetime.now(timezone.utc).isoformat(), "recorded_by": user.id,
            "method": "verbal, recorded by the field worker"}


@app.post("/api/sessions")
def create_session(body: SessionIn, user: User = Depends(require_role("asha"))) -> dict[str, Any]:
    """A new interview on the latest published version of a form; the record stays on that version for good."""
    from .db import FormDef

    if body.consent is not None and not body.consent.screening:
        raise HTTPException(status_code=422, detail="The family did not agree: the interview is not started.")
    with get_db() as db:
        fid = body.form_id or registry.BUILTIN_ID
        f = db.get(FormDef, fid)
        v = registry.latest_published(db, fid) if f is not None and f.status == "active" else None
        if v is None and body.form_id is None:  # no CBAC: the first published form
            pub = registry.published(db)
            v = pub[0][1] if pub else None
        if v is None:
            raise HTTPException(status_code=404, detail="That form is not available for interviews")
        rec = Record(created_by=user.id, language=body.lang if body.lang in LANGS else "mr", form_id=v.form_id,
                     form_version=v.version, consent=_consent_doc(body.consent, user) if body.consent else None)
        db.add(rec)
        db.commit()
        if body.consent:
            audit(db, "consent", user.id, rec.id, screening=True, share=body.consent.share,
                  notice=body.consent.notice_version)
        audit(db, "session_start", user.id, rec.id, lang=rec.language, stt=providers.stt_status()["active"],
              form_id=v.form_id, version=v.version)
        return {"record_id": rec.id, "ws_path": f"/ws/session/{rec.id}", "stt": providers.stt_status(),
                "tts": providers.tts_status(), "mock": settings.mock, "form_id": v.form_id, "form_version": v.version}


def _load_record(record_id: str, user: User) -> tuple[Record, FormSpec]:
    """A record the user may open, with the form version it is pinned to (404 / 403 otherwise)."""
    with get_db() as db:
        rec = db.get(Record, record_id)
        if not rec:
            raise HTTPException(status_code=404, detail="Record not found")
        if user.role != "supervisor" and rec.created_by != user.id:
            raise HTTPException(status_code=403, detail="Not your record")
        return rec, form_at(registry.record_dir(db, rec))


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


RECORDS_PAGE = 100  # default page of the record lists (the most a client may ask for: RECORDS_PAGE_MAX)
RECORDS_PAGE_MAX = 500


def _view_filter(q: Any, view: str) -> Any:
    """review: answers still need a look; all: everything except abandoned drafts; drafts: started and abandoned
    more than a day ago (review.DRAFT_AFTER). Plain column filters on the stored summary (summary.py)."""
    abandoned = (Record.status == "in_progress") & (Record.updated_at < datetime.now(timezone.utc) - review.DRAFT_AFTER)
    if view == "drafts":
        return q.where(abandoned)
    q = q.where(~abandoned)
    return q.where(Record.to_review > 0) if view == "review" else q


def _owned(q: Any, user: User) -> Any:
    return q if user.role == "supervisor" else q.where(Record.created_by == user.id)


@app.get("/api/records")
def list_records(flagged: bool = False, view: Literal["review", "all", "drafts"] | None = None,
                 limit: int = Query(default=RECORDS_PAGE, ge=1, le=RECORDS_PAGE_MAX),
                 before: datetime | None = None, before_id: str | None = None,
                 user: User = Depends(current_user)) -> list[dict[str, Any]]:
    """Newest first, one page at a time: for the next page pass the last row's `created_at` as `before` and its `id`
    as `before_id`. view: "review" (answers still need a look; = flagged=true), "all" (no abandoned drafts) or
    "drafts" (started and abandoned more than a day ago)."""
    view = view or ("review" if flagged else "all")
    q = _view_filter(_owned(select(Record), user), view)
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
             "created_at": _utc(r.created_at) if r.created_at else None, "locked": r.locked,
             "to_review": 0 if (draft := review.is_draft(r.status, r.updated_at, now)) else (r.to_review or 0),
             "draft": draft} for r in recs]


@app.get("/api/records/counts")
def record_counts(user: User = Depends(current_user)) -> dict[str, int]:
    """How many records each list view holds (the badges), without loading them."""
    from sqlalchemy import func

    with get_db() as db:
        return {v: db.scalar(_view_filter(_owned(select(func.count()).select_from(Record), user), v)) or 0
                for v in ("review", "all", "drafts")}


@app.get("/api/records/{record_id}")
def get_record(record_id: str, lang: str | None = None, user: User = Depends(current_user)) -> dict[str, Any]:
    return record_view(*_load_record(record_id, user), lang)


class PatchIn(BaseModel):
    answers: dict[str, Any]
    lang: str | None = None


def _write_edit(record_id: str, answers: dict[str, Any], meta: dict[str, Any], changes: list[tuple[str, Any, Any]],
                user_id: int, action: str, **detail: Any) -> bool:
    """Store an edit made in the review screen: the record's answers, one correction row per changed value, and
    the audit line. False when the record was submitted meanwhile."""
    with get_db() as db:
        rec = db.get(Record, record_id)
        if rec is None or (rec.locked and action == "edit"):
            return False
        for fid, old, new in changes:
            db.add(Correction(record_id=record_id, field_id=fid, old_value=old, new_value=new, user_id=user_id))
        rec.answers, rec.field_meta = answers, meta
        db.commit()
        audit(db, action, user_id, record_id, **detail)
        return True


async def _edit_record(record_id: str, rec: Record, edit: Any, user_id: int, action: str,
                       detail: Any = dict) -> bool:
    """Apply `edit(answers, meta) -> changes` to a record and store it. With the interview open on a device, the
    edit goes into that session first and its write joins the session's own ordered writes, so a write the session
    queued earlier can never land after the edit and undo it. `detail()`: the audit detail, read after the edit."""
    sess = SESSIONS.get(record_id)
    if sess:
        answers, meta = dict(sess.answers), copy.deepcopy(sess.meta)
    else:
        answers, meta = dict(rec.answers or {}), {k: dict(v) for k, v in (rec.field_meta or {}).items()}
    changes = edit(answers, meta)
    args = (record_id, copy.deepcopy(answers), copy.deepcopy(meta), changes, user_id, action)
    if sess:
        sess.answers, sess.meta = answers, meta
        return await sess.writer.submit(_write_edit, *args, **detail())
    return await run_in_threadpool(_write_edit, *args, **detail())


@app.patch("/api/records/{record_id}")
async def patch_record(record_id: str, body: PatchIn, user: User = Depends(require_role("asha"))) -> dict[str, Any]:
    rec, form = _load_record(record_id, user)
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

    if not await _edit_record(record_id, rec, edit, user.id, "edit",
                              lambda: {"fields": list(body.answers.keys()), "rejected": len(errors)}):
        raise HTTPException(status_code=409, detail="Record is submitted and locked")
    view = record_view(*_load_record(record_id, user), body.lang)
    view["patch_errors"] = errors
    return view


class ReviewIn(BaseModel):
    field_id: str
    action: str  # confirm | correct
    value: Any = None
    lang: str | None = None


@app.post("/api/records/{record_id}/review")
async def review_answer(record_id: str, body: ReviewIn, user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    """Supervisor confirms an answer as heard, or corrects it. Allowed on submitted records; audited."""
    rec, form = _load_record(record_id, user)  # the record's own form version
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

    if not await _edit_record(record_id, rec, edit, user.id, f"review_{body.action}", lambda: {"field": body.field_id}):
        raise HTTPException(status_code=404, detail="Record not found")
    return record_view(*_load_record(record_id, user), body.lang)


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


@app.post("/api/records/{record_id}/consent")
def record_consent(record_id: str, body: ConsentIn, user: User = Depends(current_user)) -> dict[str, Any]:
    """Record (or change) the family's consent. Before submitting, the worker who owns the record may record it
    (e.g. on an interview resumed from before consent was asked). Sharing can be withdrawn at any time, by the worker
    or a supervisor; once submitted, sharing can no longer be granted afterwards."""
    _load_record(record_id, user)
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


# ------------------------------------------------------------------ exports for government systems (P3)
def _export_or_error(fn):
    from .export.canonical import NotExportable
    from .export.service import NotApplicable

    try:
        return fn()
    except NotExportable as e:
        raise HTTPException(status_code=409, detail={"message": str(e), "code": e.code}) from e
    except NotApplicable as e:
        raise HTTPException(status_code=422, detail=str(e)) from e


@app.get("/api/records/{record_id}/export")
def export_record(record_id: str, format: Literal["json", "csv", "fhir", "abdm"] = "json",
                  user: User = Depends(require_role("supervisor"))) -> Response:
    """One submitted, consented record as JSON, CSV (+ codebook), FHIR R4 (Questionnaire + QuestionnaireResponse) or
    ABDM documents (WellnessRecord + HealthDocumentRecord). Aadhaar masked, no transcripts. Every export is audited."""
    from .export import service
    from .export.canonical import check_exportable

    rec, form = _load_record(record_id, user)
    with get_db() as db:
        collector = db.get(User, rec.created_by)
    _export_or_error(lambda: check_exportable(rec))
    with form_scope(form):  # the export builders read the record's form version
        data, media, name = _export_or_error(lambda: service.one(rec, format, collector))
    with get_db() as db:
        audit(db, "export", user.id, rec.id, format=format, records=1, form_id=rec.form_id, version=rec.form_version)
    return Response(data, media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}"',
                                                     "Cache-Control": "no-store"})


@app.get("/api/exports")
def export_records(format: Literal["json", "csv", "fhir", "abdm"] = "json", form_id: str | None = None,
                   date_from: str | None = Query(default=None, alias="from"), date_to: str | None = Query(default=None, alias="to"),
                   user: User = Depends(require_role("supervisor"))) -> Response:
    """Every submitted, consented record (optionally of one form, submitted between `from` and `to`, ISO dates,
    inclusive) in one file. Records that cannot be exported are counted in the manifest, never included."""
    from .export import service
    from .export.canonical import NotExportable, check_exportable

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


@app.get("/api/exports/log")
def export_log(user: User = Depends(require_role("supervisor"))) -> list[dict[str, Any]]:
    """Who exported what, when (the audit trail of exports)."""
    with get_db() as db:
        rows = db.scalars(select(AuditLog).where(AuditLog.action == "export").order_by(AuditLog.id.desc()).limit(500)).all()
        return [{"id": r.id, "user_id": r.user_id, "record_id": r.record_id, "detail": r.detail,
                 "created_at": r.created_at.isoformat()} for r in rows]


@app.post("/api/records/{record_id}/submit")
def submit_record(record_id: str, user: User = Depends(require_role("asha"))) -> dict[str, Any]:
    rec, form = _load_record(record_id, user)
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
    return record_view(*_load_record(record_id, user))


@app.get("/api/records/{record_id}/pdf")
def record_pdf(record_id: str, request: Request, token: str | None = Query(default=None),
               lang: str | None = None) -> Response:
    # <iframe> can't send an Authorization header, so the token may come as a query param.
    auth = (request.headers.get("authorization") or "").removeprefix("Bearer ").strip()
    user = user_from_token(token or auth)
    if not user:
        raise HTTPException(status_code=401, detail="Not logged in")
    rec, form = _load_record(record_id, user)
    pdf = _filled_pdf(rec, form, lang)
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{form.get('form_id', 'form')}-{rec.id[:8]}.pdf"', "Cache-Control": "no-store"})


@app.post("/api/records/{record_id}/audio")
async def upload_audio(record_id: str, request: Request, user: User = Depends(require_role("asha"))) -> dict[str, Any]:
    """Offline drafts: the browser keeps PCM audio in IndexedDB and uploads it here when back online."""
    _load_record(record_id, user)
    data = await bodylimit.read_body(request, bodylimit.AUDIO_MAX_BYTES)
    if not data:
        raise HTTPException(status_code=400, detail={"code": "empty"})

    def store() -> None:  # disk write off the event loop; a unique name so parts sent in one second never collide
        AUDIO_DIR.mkdir(parents=True, exist_ok=True)
        (AUDIO_DIR / f"{record_id}-{time.time_ns()}.pcm").write_bytes(data)

    await run_in_threadpool(store)
    await run_in_threadpool(_audit, "save", user.id, record_id, audio_bytes=len(data))
    return {"stored": len(data)}


@app.get("/api/tts")
async def tts(text: str, lang: str = "mr", record_id: str | None = None, if_none_match: str | None = Header(default=None),
              user: User = Depends(current_user)) -> Response:
    """Spoken question audio (logged-in users only). Fixed questionnaire sentences come from the pre-generated
    cache (see ttscache); anything else is synthesised live and never stored. `record_id`: the interview's own
    form decides which sentences are fixed (another form's questions are cached as well)."""
    if providers.tts_status()["active"] != "sarvam":
        raise HTTPException(status_code=404, detail="Server TTS not enabled; use browser speechSynthesis")
    form = _load_record(record_id, user)[1] if record_id else default_form()
    with form_scope(form):  # which sentences are fixed follows the interview's own form
        fixed = ttscache.enabled() and ttscache.is_fixed(text, lang)
    key = ttscache.cache_key(text, lang) if fixed else None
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
    return {"pages": form_pages(_load_record(record_id, user)[1])}


@app.get("/api/records/{record_id}/pages/{page}.png")
def record_page_png(record_id: str, page: int, token: str | None = Query(default=None), lang: str | None = None,
                    authorization: str | None = Header(default=None)) -> Response:
    """One page of the filled official form as a PNG (same login rules as the PDF)."""
    user = user_from_token(token or (authorization or "").removeprefix("Bearer ").strip())
    if not user:
        raise HTTPException(status_code=401, detail="Not logged in")
    rec, form = _load_record(record_id, user)
    if page not in form_pages(form):
        raise HTTPException(status_code=404, detail="No such form page")
    import pymupdf

    pdf = _filled_pdf(rec, form, lang)
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        png = doc[page].get_pixmap(dpi=int(os.environ.get("FORM_PAGE_DPI", "110"))).tobytes("png")
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, no-store"})


def _filled_pdf(rec: Record, form: FormSpec, lang: str | None) -> bytes:
    with get_db() as db:
        creator = db.get(User, rec.created_by)
    meta = {"record_id": rec.id[:8], "confirmed_by": creator.full_name if rec.locked and creator else "(not yet submitted)",
            "submitted_at": rec.submitted_at.strftime("%Y-%m-%d %H:%M UTC") if rec.submitted_at else ""}
    with form_scope(form):  # the PDF filler reads the record's form version
        return render_record(rec.answers or {}, meta, lang or rec.language)


def form_pages(form: FormSpec) -> list[int]:
    """Zero-based page numbers of the official PDF that hold answer boxes (the covering letter is left out)."""
    return sorted({v["page"] for v in load_layout(form).values() if isinstance(v, dict) and isinstance(v.get("page"), int)})


@app.post("/api/csp-report", status_code=204)
async def csp_report(request: Request) -> Response:
    """Content-Security-Policy violation reports from the browser. Logged without paths, queries (tokens) or
    sample code; identical reports are logged at most once a minute."""
    try:
        body = await bodylimit.read_body(request, 16_384)
    except HTTPException:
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


LOGIN_METHODS = {"login": "password", "google_login": "google"}


def _utc(d: datetime) -> str:
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).isoformat()  # SQLite drops the zone; stored as UTC


@app.get("/api/audit/logins")
def audit_logins(user: User = Depends(require_role("supervisor"))) -> list[dict[str, Any]]:
    """Who signed in, how (Google or login ID + password) and when: the supervisor's Activity screen, newest first."""
    with get_db() as db:
        rows = db.execute(select(AuditLog, User).join(User, AuditLog.user_id == User.id)
                          .where(AuditLog.action.in_(tuple(LOGIN_METHODS))).order_by(AuditLog.id.desc()).limit(200)).all()
        return [{"id": a.id, "name": u.full_name or u.username, "login_id": u.username, "role": u.role,
                 "method": LOGIN_METHODS[a.action], "at": _utc(a.created_at)} for a, u in rows]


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
    user = await run_in_threadpool(user_from_token, token)
    if not user:
        await ws.send_json({"type": "error", "message": "Not logged in"})
        await ws.close(code=4401)
        return
    try:
        rec, form = await run_in_threadpool(_load_record, record_id, user)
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
    # The constructor reads the record: in a worker thread (it keeps this task's form scope)
    sess = await run_in_threadpool(InterviewSession, record_id, user, emit, stt, providers.make_llm(), lang, conv, mode,
                                   form)
    SESSIONS[record_id] = sess
    LIVE[record_id] = LIVE.get(record_id, 0) + 1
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
        left = LIVE.get(record_id, 1) - 1
        if left > 0:
            LIVE[record_id] = left
        else:
            LIVE.pop(record_id, None)
        meter.log()
        ending = asyncio.ensure_future(_end_session(sess, user.id))
        try:
            await asyncio.shield(ending)  # the state is saved even when this task is cancelled (server shutdown)
        except asyncio.CancelledError:
            if not ending.done():  # the event loop is going away: keep the latest state now, blocking once
                sess.repo.save(sess._snapshot())
                _forget_session(sess)
            raise


def _forget_session(sess: InterviewSession) -> None:
    if SESSIONS.get(sess.record_id) is sess:  # a reconnect may already have put a newer session here
        SESSIONS.pop(sess.record_id, None)


async def _end_session(sess: InterviewSession, user_id: int) -> None:
    """A connection ended: stop speech, let pending AI clean-ups finish, save, forget the session, audit."""
    try:
        await sess.stt.stop()
        await sess.close()
    finally:
        _forget_session(sess)
    await run_in_threadpool(_audit, "save", user_id, sess.record_id, phase=sess.phase)
