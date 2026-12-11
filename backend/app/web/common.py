"""Small helpers shared by the routers."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from ..db import audit, get_db


def audit_line(action: str, user_id: int | None, record_id: str | None = None, **detail: Any) -> None:
    """One audit line in its own database session (for async routes: call it through run_in_threadpool)."""
    with get_db() as db:
        audit(db, action, user_id, record_id, **detail)


def utc_iso(d: datetime) -> str:
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).isoformat()  # SQLite drops the zone; stored as UTC
