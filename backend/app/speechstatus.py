"""Health of the speech services as the interviews see them (for the supervisor screen, not the ASHA).

Passive: every Sarvam STT/TTS success or failure updates the state, so "out of credits" shows up as soon as an
interview hits it instead of only in the server log. No content is kept: only a state, a short code and a time.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

_STATE: dict[str, dict[str, Any]] = {}


def _classify(message: str) -> str:
    m = message.lower()
    if "credit" in m or "quota" in m or "insufficient" in m:
        return "out_of_credits"
    if "subscription" in m and "key" in m or "invalid_api_key" in m or "401" in m or "403" in m:
        return "key_rejected"
    return "unavailable"


def ok(service: str) -> None:
    cur = _STATE.get(service)
    if not cur or cur["state"] != "ok":
        _STATE[service] = {"state": "ok", "since": datetime.now(timezone.utc).isoformat()}


def failed(service: str, message: str) -> None:
    state = _classify(message or "")
    cur = _STATE.get(service)
    if not cur or cur["state"] != state:
        _STATE[service] = {"state": state, "since": datetime.now(timezone.utc).isoformat()}


def snapshot(configured: dict[str, bool]) -> dict[str, Any]:
    """{service: {state: ok|out_of_credits|key_rejected|unavailable|not_used_yet|not_configured, since}}"""
    out = {}
    for service, on in configured.items():
        out[service] = _STATE.get(service, {"state": "not_used_yet", "since": None}) if on else \
            {"state": "not_configured", "since": None}
    return out


def reset() -> None:
    _STATE.clear()
