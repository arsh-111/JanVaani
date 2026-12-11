"""The browser extension's daily Sarvam allowance per user (seconds, India time)."""
from __future__ import annotations

import io
import wave
from datetime import datetime, timedelta, timezone

from ..db import User, get_db


IST = timezone(timedelta(hours=5, minutes=30))


def clip_seconds(wav: bytes) -> int | None:
    """Length of a WAV clip, rounded up to whole seconds as Sarvam bills it; None if it is not a readable WAV."""
    try:
        with wave.open(io.BytesIO(wav)) as w:
            return -(-w.getnframes() // w.getframerate())
    except (wave.Error, EOFError, ZeroDivisionError):
        return None


def stt_used(user: User) -> int:
    """Seconds this user sent to Sarvam today (India time), kept on the user so restarts don't reset it."""
    usage = (user.profile or {}).get("stt_usage") or {}
    return int(usage.get("seconds", 0)) if usage.get("day") == datetime.now(IST).date().isoformat() else 0


def stt_charge(user_id: int, seconds: int) -> None:
    with get_db() as db:
        u = db.get(User, user_id)
        if u:
            u.profile = {**(u.profile or {}), "stt_usage": {"day": datetime.now(IST).date().isoformat(),
                                                          "seconds": stt_used(u) + seconds}}
            db.commit()
