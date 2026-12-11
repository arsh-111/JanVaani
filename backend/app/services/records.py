"""Records: access, edits in step with a live interview, list queries, filled PDF."""
from __future__ import annotations

import asyncio
import copy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .live import SESSIONS
from .. import review
from ..errors import Forbidden, NotFound
from ..config import settings
from ..db import Correction, Record, User, audit, get_db
from ..forms import FormSpec, form_scope, get_form as form_at, load_layout, registry
from ..pdf import render_record


AUDIO_DIR = Path(settings.database_url.removeprefix("sqlite:///")).parent / "audio" if settings.database_url.startswith("sqlite:///") else Path("data/audio")


def load_record(record_id: str, user: User) -> tuple[Record, FormSpec]:
    """A record the user may open, with the form version it is pinned to (404 / 403 otherwise)."""
    with get_db() as db:
        rec = db.get(Record, record_id)
        if not rec:
            raise NotFound("Record not found")
        if user.role != "supervisor" and rec.created_by != user.id:
            raise Forbidden("Not your record")
        return rec, form_at(registry.record_dir(db, rec))


RECORDS_PAGE = 100  # default page of the record lists (the most a client may ask for: RECORDS_PAGE_MAX)


RECORDS_PAGE_MAX = 500


def view_filter(q: Any, view: str) -> Any:
    """review: answers still need a look; all: everything except abandoned drafts; drafts: started and abandoned
    more than a day ago (review.DRAFT_AFTER). Plain column filters on the stored summary (summary.py)."""
    abandoned = (Record.status == "in_progress") & (Record.updated_at < datetime.now(timezone.utc) - review.DRAFT_AFTER)
    if view == "drafts":
        return q.where(abandoned)
    q = q.where(~abandoned)
    return q.where(Record.to_review > 0) if view == "review" else q


def owned(q: Any, user: User) -> Any:
    return q if user.role == "supervisor" else q.where(Record.created_by == user.id)


def write_edit(record_id: str, answers: dict[str, Any], meta: dict[str, Any], changes: list[tuple[str, Any, Any]],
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


async def edit_record(record_id: str, rec: Record, edit: Any, user_id: int, action: str,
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
        return await sess.writer.submit(write_edit, *args, **detail())
    return await asyncio.to_thread(write_edit, *args, **detail())


def filled_pdf(rec: Record, form: FormSpec, lang: str | None) -> bytes:
    with get_db() as db:
        creator = db.get(User, rec.created_by)
    meta = {"record_id": rec.id[:8], "confirmed_by": creator.full_name if rec.locked and creator else "(not yet submitted)",
            "submitted_at": rec.submitted_at.strftime("%Y-%m-%d %H:%M UTC") if rec.submitted_at else ""}
    with form_scope(form):  # the PDF filler reads the record's form version
        return render_record(rec.answers or {}, meta, lang or rec.language)


def form_pages(form: FormSpec) -> list[int]:
    """Zero-based page numbers of the official PDF that hold answer boxes (the covering letter is left out)."""
    return sorted({v["page"] for v in load_layout(form).values() if isinstance(v, dict) and isinstance(v.get("page"), int)})
