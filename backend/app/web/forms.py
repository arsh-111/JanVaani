"""Form library: upload a PDF, review and edit the draft, place answers, map standards, publish."""
from __future__ import annotations

import logging
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import select

from .meta import health
from .. import bodylimit, ttscache
from ..auth import current_user, require_role, user_from_token
from ..db import User, audit, get_db
from ..forms import LANGS, form_scope, get_form as form_at, registry, worker_field

router = APIRouter()
log = logging.getLogger("JanVaani")


def _form_view(form: dict[str, Any], report: dict[str, Any], uploaded: bool,
               layout: dict[str, Any] | None = None) -> dict[str, Any]:
    """What was read from a form PDF, for the supervisor: questions, options, scores, pages, conditions, groups.
    `form` is the stored questionnaire: a household block's questions appear once (as the template)."""
    from ..forms import describe_condition

    secs = {s["id"]: s["title"]["en"] for s in form["sections"]}
    by_id = {f["id"]: f for f in form["fields"]}
    layout = layout or {}

    from ..pdfform import localize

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
                  "worker": worker_field(f), "prefill": f.get("prefill"), "worker_suggested": bool(f.get("worker_suggested")),
                  "ai": bool(f.get("ai")) and not f.get("human"), "ai_note": f.get("ai_note"),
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
    from ..pdfform.store import read_draft

    got = read_draft(registry.dir_of(v))
    if not got:
        raise HTTPException(status_code=404, detail="The files of this form version are missing")
    form, layout, report = got
    from ..pdfform import formai

    return {**_form_view(form, report, not v.builtin, layout), **_version_row(v), "draft": v.status == "draft",
            "library_version": v.version, "form_ai": formai.enabled()}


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


@router.get("/api/forms")
def list_forms(user: User = Depends(current_user)) -> list[dict[str, Any]]:
    """Forms an interview can be started on (every active form's latest published version). Supervisors also get
    archived forms, drafts and the version history."""
    from ..db import FormDef, FormVersion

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


@router.post("/api/forms")
async def upload_form(request: Request, form_id: str | None = None, ai: bool = True,
                      user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    """Upload a form PDF (raw application/pdf body). It is read into a *draft* version: of `form_id` when given,
    else of the form its title names (new or existing). The supervisor reviews and edits it, then publishes it;
    interviews never see a draft. Reading and OCR run on this server; when form AI is on (formai.py) the blank
    form's wording then goes to Groq once, to tidy the questions (as suggestions to review). ai=false skips that
    step here: the page calls .../tidy next, so it can show each step's progress."""
    from ..pdfform.store import FormPdfError

    data = await bodylimit.read_body(request, bodylimit.PDF_MAX_BYTES)
    name = (request.headers.get("x-filename") or "form.pdf").replace("/", "_").replace("\\", "_")[:120]

    def work() -> Any:
        with get_db() as db:
            v = registry.create_from_upload(db, data, name, user.id, form_id)
            from ..pdfform import localize

            localize.fill_from_memory(db, registry.dir_of(v), fresh=True)  # wording translated before is reused at once
            return v

    try:
        v = await run_in_threadpool(work)
    except (FormPdfError, registry.RegistryError) as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    ai = await run_in_threadpool(_tidy, v, 25.0) if ai else None
    with get_db() as db:
        v = registry.get_version(db, v.form_id, v.version)
        view = _version_view(v)
        audit(db, "form_upload", user.id, None, form_id=v.form_id, version=v.version, filename=name,
              sha256=v.sha256, questions=len(view["questions"]))
        return {**view, "ai": ai}


@router.get("/api/forms/{form_id}/versions/{version}")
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
    answered_by: Literal["respondent", "worker"] | None = None  # the family, or the interviewer themselves
    prefill: str | None = None  # interviewer questions: "user.<detail>" / "today"; "" = typed at each interview


@router.patch("/api/forms/{form_id}/versions/{version}/fields/{field_id}")
def edit_form_field(form_id: str, version: int, field_id: str, body: DraftFieldIn,
                    user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    """Edit one question of a draft: label, spoken prompts (each language), type, kind, required, options,
    include / exclude. Wording typed in Marathi / Hindi is remembered for later forms (translation memory)."""
    from ..pdfform import localize
    from ..pdfform.store import FormPdfError, edit_draft_field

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


@router.patch("/api/forms/{form_id}/versions/{version}")
def edit_form_version(form_id: str, version: int, body: DraftFormIn,
                      user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    from ..pdfform.store import FormPdfError, edit_draft_form

    with get_db() as db:
        v = _draft_or_422(db, form_id, version)
        patch = body.model_dump(exclude_none=True)
        try:
            if "source_lang" in patch:
                from ..pdfform import localize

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


@router.post("/api/forms/{form_id}/versions/{version}/fields")
def add_form_field(form_id: str, version: int, body: NewFieldIn,
                   user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    """Add a question the reader missed. It is asked like any other and printed on an "Additional questions" page
    at the end of the filled PDF (it has no place on the original)."""
    from ..pdfform.store import FormPdfError, add_draft_field

    with get_db() as db:
        v = _draft_or_422(db, form_id, version)
        try:
            f = add_draft_field(registry.dir_of(v), body.model_dump(exclude_none=True))
        except FormPdfError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        audit(db, "form_draft_add", user.id, None, form_id=form_id, version=version, field=f["id"], type=f["type"])
        return {**_version_view(v), "added_id": f["id"]}


@router.delete("/api/forms/{form_id}/versions/{version}/fields/{field_id}")
def delete_form_field(form_id: str, version: int, field_id: str,
                      user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    """Delete a question from a draft (stray text read as a question, a duplicate...). Published versions never change."""
    from ..pdfform.store import FormPdfError, delete_draft_field

    with get_db() as db:
        v = _draft_or_422(db, form_id, version)
        try:
            delete_draft_field(registry.dir_of(v), field_id)
        except FormPdfError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        audit(db, "form_draft_delete", user.id, None, form_id=form_id, version=version, field=field_id)
        return _version_view(v)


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


@router.get("/api/forms/{form_id}/versions/{version}/pages")
def form_version_pages(form_id: str, version: int, user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    """The PDF's pages, where each question's answer goes, and printed text no question covers (possibly missed)."""
    from ..pdfform import marker
    from ..pdfform.store import FormPdfError

    with get_db() as db:
        d = registry.dir_of(_version_or_404(db, form_id, version))
    try:
        return {"pages": marker.pages(d), "boxes": marker.boxes(d), "missed": marker.missed(d)}
    except FormPdfError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


@router.get("/api/forms/{form_id}/versions/{version}/pages/{page}.png")
def form_version_page_png(form_id: str, version: int, page: int, dpi: int | None = None, token: str | None = Query(default=None),
                          authorization: str | None = Header(default=None)) -> Response:
    """One blank page of the form as a PNG, for marking boxes on it (an <img> cannot send a header: token query)."""
    from ..pdfform import marker
    from ..pdfform.store import FormPdfError

    _supervisor_from(token, authorization)
    with get_db() as db:
        d = registry.dir_of(_version_or_404(db, form_id, version))
    try:
        png = marker.page_png(d, page, dpi)
    except FormPdfError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, no-store"})


@router.post("/api/forms/{form_id}/versions/{version}/pages/{page}/read")
def form_version_read_box(form_id: str, version: int, page: int, body: BoxIn,
                          user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    """The printed words inside a drawn box (text layer, else OCR of that box), to pre-fill a question's label."""
    from ..pdfform import marker
    from ..pdfform.store import FormPdfError

    with get_db() as db:
        d = registry.dir_of(_version_or_404(db, form_id, version))
    try:
        return marker.read_box(d, page, body.rect)
    except FormPdfError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e


@router.put("/api/forms/{form_id}/versions/{version}/fields/{field_id}/place")
def place_form_field(form_id: str, version: int, field_id: str, body: PlaceIn,
                     user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    """Move or resize where a question's answer is written / circled on the PDF (drafts only)."""
    from ..pdfform import marker
    from ..pdfform.store import FormPdfError

    with get_db() as db:
        v = _draft_or_422(db, form_id, version)
        try:
            marker.set_place(registry.dir_of(v), field_id, body.model_dump(exclude_none=True)
                             | ({"option_rects": body.option_rects} if body.option_rects is not None else {}))
        except FormPdfError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        audit(db, "form_draft_place", user.id, None, form_id=form_id, version=version, field=field_id)
        return _version_view(v)


@router.get("/api/forms/{form_id}/versions/{version}/standards")
def form_standards(form_id: str, version: int, user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    """How the form's questions map to standards (roles, LOINC / SNOMED CT codes), with the choices for each."""
    from ..export import standards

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


@router.put("/api/forms/{form_id}/versions/{version}/standards")
def set_form_standards(form_id: str, version: int, body: StandardsIn,
                       user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    """Map to standards (drafts only: a published version, and what its exports say, never changes)."""
    import json as _json

    from ..export import standards
    from ..forms import reload_form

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


@router.post("/api/forms/{form_id}/versions/{version}/translate")
def translate_form_version(form_id: str, version: int, user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    """One-time translation of the draft into the two languages it is not printed in (en / hi / mr): translation
    memory first, then the local IndicTrans2 models (any direction, on this server; nothing is sent to an external
    service). Machine text is marked for the supervisor to check before publishing."""
    from ..pdfform import localize

    with get_db() as db:
        v = _draft_or_422(db, form_id, version)
        stats = localize.translate_draft(db, registry.dir_of(v))
        audit(db, "form_translate", user.id, None, form_id=form_id, version=version, **stats)
        return {**_version_view(v), "translation": stats}


def _tidy(v: Any, deadline_s: float) -> dict[str, Any] | None:
    """Form AI over a draft: suggestions only, never an error for the supervisor (the form stays as read)."""
    from ..pdfform import formai

    if not formai.enabled():
        return None
    try:
        return formai.tidy_draft(registry.dir_of(v), deadline_s=deadline_s)
    except Exception:  # noqa: BLE001  the upload never fails because of the AI step
        log.exception("form AI tidy failed")
        return {"failed": True}


@router.post("/api/forms/{form_id}/versions/{version}/tidy")
def tidy_form_version(form_id: str, version: int, user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    """Tidy with AI (again): the draft's questions the AI has not looked at yet and the supervisor has not edited."""
    from ..pdfform import formai

    if not formai.enabled():
        raise HTTPException(status_code=409, detail={"code": "form_ai_off"})
    with get_db() as db:
        v = _draft_or_422(db, form_id, version)
    stats = _tidy(v, 120.0)
    with get_db() as db:
        v = _draft_or_422(db, form_id, version)
        audit(db, "form_ai_tidy", user.id, None, form_id=form_id, version=version,
              **{k: val for k, val in (stats or {}).items() if isinstance(val, (int, bool))})
        return {**_version_view(v), "ai": stats}


@router.post("/api/forms/{form_id}/versions/{version}/publish")
def publish_form_version(form_id: str, version: int, user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    """The reviewed draft becomes the form's published version: new interviews on this form use it (interviews
    already started stay on their own version)."""
    from ..pdfform.store import FormPdfError

    with get_db() as db:
        v = _draft_or_422(db, form_id, version)
        try:
            registry.publish(db, v, user.id)
        except (FormPdfError, registry.RegistryError) as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        view = _version_view(v)
        audit(db, "form_publish", user.id, None, form_id=form_id, version=version, sha256=v.sha256,
              questions=len(view["questions"]))
    from .. import ttscache

    ttscache.warm_in_background(registry.dir_of(v))  # spoken questions synthesised once per published version
    return view


@router.delete("/api/forms/{form_id}/versions/{version}", status_code=204)
def discard_form_version(form_id: str, version: int, user: User = Depends(require_role("supervisor"))) -> Response:
    with get_db() as db:
        v = _draft_or_422(db, form_id, version)
        registry.discard(db, v)
        audit(db, "form_draft_discard", user.id, None, form_id=form_id, version=version)
    return Response(status_code=204)


@router.post("/api/forms/{form_id}/versions/{version}/edit")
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


@router.post("/api/forms/{form_id}/archive")
def archive_form(form_id: str, body: ArchiveIn, user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    """Archived forms are hidden from field workers (records already made on them stay as they are)."""
    with get_db() as db:
        try:
            f = registry.set_archived(db, form_id, body.archived)
        except registry.RegistryError as e:
            raise HTTPException(status_code=404, detail=str(e)) from e
        audit(db, "form_archive" if body.archived else "form_unarchive", user.id, None, form_id=form_id)
        return {"form_id": f.id, "status": f.status}


@router.get("/api/forms/{form_id}/versions/{version}/{kind}.pdf")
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
            from ..pdfform.fill import render_record as fill, sample_answers

            data = fill(sample_answers(), {"record_id": "SAMPLE", "confirmed_by": "(synthetic sample data)"})
        elif kind in ("overlay", "grid"):
            from ..pdfform import debug

            data = debug.overlay() if kind == "overlay" else debug.grid()
        else:
            raise HTTPException(status_code=404, detail="Unknown PDF")
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{form_id}-v{version}-{kind}.pdf"',
                             "Cache-Control": "no-store"})
