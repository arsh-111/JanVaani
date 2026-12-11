"""Supervisor review: which answers of a record need a human look, and Confirm / Correct on them.

An answer needs a look when the interview could not settle it: skipped or marked for review (`needs_review`),
waiting for typed entry (`manual_pending`), failing validation (missing / out of range / contradiction), or
accepted with low recognition confidence (amber). Confirm accepts the value as heard; Correct sets a validated new
value (logged as a correction). Both mark the answer `reviewed`, are audited, and work on submitted records too
(the PDF is rendered from the answers, so it follows the correction).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from .forms import COMPUTED, FormSpec, applicable_fields, current_form
from .validation import validate_record

LOW_CONFIDENCE = 0.80  # below: amber ("needs a look"), same line as the interview's green badge
SETTLED = {"reviewed", "edited", "manual", "prefilled"}
DRAFT_AFTER = timedelta(hours=24)


def _empty(v: Any) -> bool:
    return v is None or v == "" or v == []


def open_items(answers: dict[str, Any], meta: dict[str, Any], form: FormSpec | None = None) -> list[dict[str, str]]:
    """[{field_id, reason}] for every answer that still needs a human look, in form order."""
    form = current_form(form)
    issues = {i.field_id: i.code for i in validate_record(answers, form=form)}
    out = []
    for f in applicable_fields(answers, form):
        if f["type"] in COMPUTED:
            continue
        fid = f["id"]
        m = meta.get(fid, {})
        status, conf = m.get("status"), m.get("confidence")
        if status == "reviewed" and fid not in issues:
            continue
        if fid in issues:
            reason = issues[fid]
        elif status in ("needs_review", "manual_pending"):
            reason = status
        elif conf is not None and conf < LOW_CONFIDENCE and status not in SETTLED and not _empty(answers.get(fid)):
            reason = "low_confidence"
        else:
            continue
        out.append({"field_id": fid, "reason": reason})
    return out


def is_draft(status: str, updated_at: datetime | None, now: datetime | None = None) -> bool:
    """An interview that was started and abandoned (not finished) more than a day ago."""
    if status != "in_progress" or updated_at is None:
        return False
    now = now or datetime.now(timezone.utc)
    ts = updated_at if updated_at.tzinfo else updated_at.replace(tzinfo=timezone.utc)
    return now - ts > DRAFT_AFTER


def mark_reviewed(meta: dict[str, Any], fid: str, user_id: int, how: str, value: Any) -> None:
    m = meta.setdefault(fid, {})
    m.update(status="reviewed", reviewed_by=user_id, review=how, value=value,
             reviewed_at=datetime.now(timezone.utc).isoformat())
    if how == "correct":
        m.update(confidence=1.0, method="supervisor")


def field(fid: str, form: FormSpec | None = None) -> dict[str, Any] | None:
    f = current_form(form)["by_id"].get(fid)
    return f if f and f["type"] not in COMPUTED else None
