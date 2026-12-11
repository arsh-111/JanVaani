"""What the record lists show (respondent name, score, answers still to review), stored on the record whenever its
answers change, so the lists are plain indexed queries instead of re-validating every record on every view.

The values are refreshed by a flush hook, so every way of writing a record (live interview, review edits,
supervisor review, submit) keeps them current without remembering to.
"""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import event, inspect, select
from sqlalchemy.orm import Session

from .db import Record

log = logging.getLogger("JanVaani.summary")
_WATCHED = ("answers", "field_meta", "status", "form_id", "form_version")


def compute(answers: dict[str, Any], meta: dict[str, Any]) -> dict[str, Any]:
    """The list values for one record, from the form in scope (see forms.form_scope)."""
    from . import review, scoring
    from .forms import display_name, load_form

    scored = load_form().get("scoring", {}).get("enabled", False)
    return {"summary_name": (display_name(answers) or None),
            "summary_score": scoring.compute(answers)["total"] if scored else None,
            "to_review": len(review.open_items(answers, meta))}


def refresh(db: Session, rec: Record) -> None:
    from .forms import form_scope, registry

    with db.no_autoflush, form_scope(registry.record_dir(db, rec)):
        try:
            values = compute(dict(rec.answers or {}), dict(rec.field_meta or {}))
        except Exception as e:  # noqa: BLE001  a broken form file must never block saving answers
            log.warning("record summary not updated: %s", type(e).__name__)
            return
    name = values["summary_name"]
    rec.summary_name = str(name)[:120] if name is not None else None
    rec.summary_score = values["summary_score"]
    rec.to_review = values["to_review"]


def _before_flush(db: Session, _ctx: Any, _instances: Any) -> None:
    for obj in list(db.new) + list(db.dirty):
        if not isinstance(obj, Record):
            continue
        state = inspect(obj)
        if obj in db.new or obj.to_review is None or any(state.attrs[a].history.has_changes() for a in _WATCHED):
            refresh(db, obj)


def install() -> None:
    if not event.contains(Session, "before_flush", _before_flush):
        event.listen(Session, "before_flush", _before_flush)


def backfill(db: Session, batch: int = 200) -> int:
    """Records written before the summary columns existed (to_review is NULL). Done once at start-up."""
    done = 0
    while True:
        recs = db.scalars(select(Record).where(Record.to_review.is_(None)).limit(batch)).all()
        if not recs:
            return done
        for rec in recs:
            refresh(db, rec)
            if rec.to_review is None:  # the form could not be read: count it as needing a look, never loop on it
                rec.to_review = 1
        db.commit()
        done += len(recs)
