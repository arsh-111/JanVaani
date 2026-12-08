"""The form library: every questionnaire the app can run, its versions, and where each version's files are.

  forms           one row per paper form (slug id, title, active | archived)
  form_versions   draft -> published -> retired; files in FORM_STORE/forms/<form_id>/v<n>/
                  (form.json, layout.json, report.json, analysis.json, template.pdf, overrides.json)
  records         form_id + form_version: the version an interview was started on, kept for good

The built-in CBAC (generated into app/forms/active when the image is built) is registered as cbac v1. A published
version is never edited: editing makes a new draft version (copy), and publishing it retires the previous one while
records already on it keep rendering with their own files. Forms uploaded before the library existed
(FORM_STORE/active and FORM_STORE/draft) are adopted on the first start.
"""
from __future__ import annotations

import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from . import BUNDLED_DIR, reload_form, set_default_dir, store_dir

BUILTIN_ID = "cbac"


class RegistryError(ValueError):
    pass


def _db():
    from .. import db as dbmod  # late import: app.db imports this module at start-up

    return dbmod


def versions_root() -> Path:
    return store_dir() / "forms"


def version_path(form_id: str, version: int) -> Path:
    return versions_root() / form_id / f"v{version}"


def dir_of(v: Any) -> Path:
    return BUNDLED_DIR if v.builtin else version_path(v.form_id, v.version)


def _read_form(d: Path) -> dict[str, Any]:
    return json.loads((d / "form.json").read_text(encoding="utf-8"))


def slug(text: str, n: int = 40) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:n].strip("_")
    return s or "form"


# ------------------------------------------------------------------ start-up
def sync(db: Session) -> None:
    m = _db()
    if (BUNDLED_DIR / "form.json").exists() and db.get(m.FormDef, BUILTIN_ID) is None:
        form = _read_form(BUNDLED_DIR)
        db.add(m.FormDef(id=BUILTIN_ID, title=form.get("short_title") or form.get("title") or {"en": "CBAC"}))
        db.flush()
        db.add(m.FormVersion(form_id=BUILTIN_ID, version=1, status="published", builtin=True,
                             sha256=form.get("source", {}).get("sha256", ""),
                             filename=form.get("source", {}).get("filename", "cbac_official.pdf"),
                             question_count=len(form.get("fields", [])), published_at=_now()))
        db.commit()
    _adopt_legacy(db)
    refresh_default(db)


def _adopt_legacy(db: Session) -> None:
    """Folders of the single-form layout (before the library) become versions of their form."""
    m = _db()
    for name, status in (("active", "published"), ("draft", "draft")):
        d = store_dir() / name
        if not (d / "form.json").exists():
            continue
        form = _read_form(d)
        fid = slug(form.get("form_id") or form.get("title", {}).get("en", "form"))
        v = _register(db, fid, form, d, status, user_id=None, move=True)
        if status == "published":
            _retire_others(db, fid, v.version)
            # records made while that upload was the active form were shown with it: keep it that way
            db.execute(update(m.Record).where(m.Record.form_id.is_(None)).values(form_id=fid, form_version=v.version))
        db.commit()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _register(db: Session, fid: str, form: dict[str, Any], src: Path, status: str, user_id: int | None,
              move: bool) -> Any:
    m = _db()
    if db.get(m.FormDef, fid) is None:
        db.add(m.FormDef(id=fid, title=form.get("short_title") or form.get("title") or {"en": fid}, created_by=user_id))
        db.flush()
    n = 1 + max([v.version for v in db.scalars(select(m.FormVersion).where(m.FormVersion.form_id == fid))], default=0)
    target = version_path(fid, n)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():  # left over from an interrupted earlier attempt
        shutil.rmtree(target)
    (shutil.move if move else shutil.copytree)(str(src), str(target))
    _stamp(target, fid, n)
    form = _read_form(target)
    v = m.FormVersion(form_id=fid, version=n, status=status, sha256=form.get("source", {}).get("sha256", ""),
                      filename=form.get("source", {}).get("filename", ""), created_by=user_id,
                      question_count=len([f for f in form.get("fields", []) if not f.get("excluded")]),
                      published_at=_now() if status == "published" else None)
    db.add(v)
    db.flush()
    return v


def _stamp(d: Path, fid: str, n: int) -> None:
    """The library's id and version number go into form.json (the questionnaire carries its own identity)."""
    form = _read_form(d)
    form["form_id"], form["library_version"] = fid, n
    (d / "form.json").write_text(json.dumps(form, ensure_ascii=False, indent=1), encoding="utf-8")


def _retire_others(db: Session, fid: str, keep: int) -> None:
    m = _db()
    for v in db.scalars(select(m.FormVersion).where(m.FormVersion.form_id == fid,
                                                   m.FormVersion.status == "published", m.FormVersion.version != keep)):
        v.status = "retired"


def refresh_default(db: Session) -> None:
    """Outside a record's scope the app shows the default form: the latest published CBAC, else any published form."""
    pub = published(db)
    best = next((v for f, v in pub if f.id == BUILTIN_ID), None) or (pub[0][1] if pub else None)
    set_default_dir(dir_of(best) if best else None)
    reload_form()


# ------------------------------------------------------------------ queries
def published(db: Session, include_archived: bool = False) -> list[tuple[Any, Any]]:
    """(form, its latest published version) for every form that has one, newest form first after the built-in."""
    m = _db()
    out = []
    for f in db.scalars(select(m.FormDef).order_by(m.FormDef.created_at)):
        if f.status != "active" and not include_archived:
            continue
        v = latest_published(db, f.id)
        if v is not None:
            out.append((f, v))
    return out


def latest_published(db: Session, form_id: str) -> Any:
    m = _db()
    return db.scalars(select(m.FormVersion).where(m.FormVersion.form_id == form_id, m.FormVersion.status == "published")
                      .order_by(m.FormVersion.version.desc())).first()


def get_version(db: Session, form_id: str, version: int) -> Any:
    m = _db()
    v = db.scalars(select(m.FormVersion).where(m.FormVersion.form_id == form_id,
                                               m.FormVersion.version == version)).first()
    if v is None:
        raise RegistryError("Unknown form version.")
    return v


def draft_of(db: Session, form_id: str) -> Any:
    m = _db()
    return db.scalars(select(m.FormVersion).where(m.FormVersion.form_id == form_id,
                                                  m.FormVersion.status == "draft")).first()


def record_dir(db: Session, rec: Any) -> Path:
    """The folder of the form version a record was started on (records from before the library: built-in CBAC)."""
    if not rec.form_id:
        return BUNDLED_DIR
    try:
        return dir_of(get_version(db, rec.form_id, rec.form_version))
    except RegistryError:
        return BUNDLED_DIR


# ------------------------------------------------------------------ changes
def create_from_upload(db: Session, pdf: bytes, filename: str, user_id: int | None,
                       form_id: str | None = None) -> Any:
    """Read an uploaded PDF into a new *draft* version: of `form_id` when given, else of the form its title names
    (a new form, or the next version of a form with the same id). An older draft of that form is replaced."""
    from ..pdfform.store import ingest

    m = _db()
    if form_id and db.get(m.FormDef, form_id) is None:
        raise RegistryError("Unknown form.")
    tmp = versions_root() / f".upload-{_now().strftime('%Y%m%d%H%M%S%f')}"
    try:
        ingest(pdf, filename, target=tmp)
        form = _read_form(tmp)
        fid = form_id or slug(form.get("form_id") or form.get("title", {}).get("en", "form"))
        old = draft_of(db, fid)
        if old is not None:
            discard(db, old)
        v = _register(db, fid, form, tmp, "draft", user_id, move=True)
        db.commit()
        return v
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def new_draft_from(db: Session, form_id: str, version: int, user_id: int | None) -> Any:
    """Edit a published form: copy that version into a new draft (the published one stays as it is)."""
    src = get_version(db, form_id, version)
    if draft_of(db, form_id) is not None:
        raise RegistryError("This form already has a draft: edit or discard it first.")
    form = _read_form(dir_of(src))
    v = _register(db, form_id, form, dir_of(src), "draft", user_id, move=False)
    db.commit()
    return v


def publish(db: Session, v: Any, user_id: int | None) -> Any:
    from ..pdfform.store import finalize_draft

    if v.status != "draft":
        raise RegistryError("Only a draft can be published.")
    finalize_draft(dir_of(v))
    form = _read_form(dir_of(v))
    v.status, v.published_by, v.published_at = "published", user_id, _now()
    v.question_count = len(form.get("fields", []))
    _retire_others(db, v.form_id, v.version)
    f = db.get(_db().FormDef, v.form_id)
    f.title = form.get("short_title") or form.get("title") or f.title
    db.commit()
    refresh_default(db)
    return v


def discard(db: Session, v: Any) -> None:
    if v.status != "draft":
        raise RegistryError("Only a draft can be discarded.")
    shutil.rmtree(dir_of(v), ignore_errors=True)
    fid = v.form_id
    db.delete(v)
    db.flush()
    m = _db()
    if not db.scalars(select(m.FormVersion).where(m.FormVersion.form_id == fid)).first():
        f = db.get(m.FormDef, fid)  # a brand-new form whose only draft was discarded: nothing left of it
        if f is not None:
            db.delete(f)
    db.commit()
    reload_form()


def set_archived(db: Session, form_id: str, archived: bool) -> Any:
    m = _db()
    f = db.get(m.FormDef, form_id)
    if f is None:
        raise RegistryError("Unknown form.")
    f.status = "archived" if archived else "active"
    db.commit()
    refresh_default(db)
    return f
