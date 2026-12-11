"""The interviewer's own details on a form (name, badge, district, date...): filled before the family is asked
anything, from the interviewer's profile or typed by them, never from what the family says."""
from __future__ import annotations

import re
from typing import Any

from ..db import User
from ..errors import Forbidden, Invalid
from ..forms import PROFILE_KEYS, SUPERVISOR_KEYS, FormSpec, prefill_values, worker_fields
from ..validation import validate_field

MAX_PROFILE_VALUE = 120
_BADGE = re.compile(r"^[A-Za-z0-9/-]{1,32}$")


def profile_values(user: User) -> dict[str, Any]:
    p = dict(user.profile or {})
    p.setdefault("name", user.full_name)
    return p


def _profile_key(f: dict[str, Any]) -> str | None:
    src = f.get("prefill") or ""
    return src.split(".", 1)[1] if src.startswith("user.") else None


def details(form: FormSpec, user: User) -> list[dict[str, Any]]:
    """What the "Before you start" card shows: each interviewer question, with the value from the profile."""
    pre = prefill_values(profile_values(user), form)
    out = []
    for f in worker_fields(form):
        key = _profile_key(f)
        out.append({"field_id": f["id"], "label": f["label"], "type": f["type"], "kind": f.get("kind"),
                    "required": bool(f.get("required")), "prefill": f.get("prefill"), "value": pre.get(f["id"]),
                    "profile_key": key, "can_remember": bool(key) and key not in SUPERVISOR_KEYS,
                    "options": [{"value": o["value"], "label": o["label"]} for o in f.get("options", [])]})
    return out


def initial_answers(form: FormSpec, user: User, given: dict[str, Any] | None
                    ) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """(answers, field_meta, profile updates) for a new record. Without `given` (an older client) the profile's
    values are used as they are. A value the interviewer typed or changed is checked like any typed answer; an
    empty required one stays empty, so the record's review shows it as missing (the interview is not held up)."""
    pre = prefill_values(profile_values(user), form)
    fields = {f["id"]: f for f in worker_fields(form)}
    given = {k: v for k, v in (given or {}).items() if k in fields} if given is not None else None
    answers: dict[str, Any] = {}
    meta: dict[str, Any] = {}
    remember: dict[str, Any] = {}
    for fid, f in fields.items():
        typed = given is not None and fid in given
        value = given[fid] if typed else pre.get(fid)
        if isinstance(value, str):
            value = value.strip()
        if value in (None, "", []):
            if typed:  # cleared on purpose: the profile must not fill it back in on resume
                meta[fid] = {"status": "skipped", "attempts": 0, "clarifications": 0, "method": "worker"}
            continue
        coerced, issues = validate_field(fid, value, answers, form=form)
        if issues:
            raise Invalid({"code": "worker_detail_invalid", "field_id": fid, "message": issues[0].message})
        answers[fid] = coerced
        same = not typed or value == pre.get(fid)
        meta[fid] = {"status": "prefilled" if same else "manual", "attempts": 0, "clarifications": 0,
                     "confidence": 1.0, "method": "prefill" if same else "worker"}
        key = _profile_key(f)
        if typed and not same and key and key not in SUPERVISOR_KEYS:
            remember[key] = coerced
    return answers, meta, remember


def clean_profile(patch: dict[str, Any], *, supervisor: bool) -> dict[str, str]:
    """Checked profile changes: known keys only, trimmed and capped; badge number and district by a supervisor only."""
    out: dict[str, str] = {}
    for key, value in patch.items():
        if key not in PROFILE_KEYS:
            raise Invalid({"code": "profile_unknown_key", "key": key})
        if key in SUPERVISOR_KEYS and not supervisor:
            raise Forbidden({"code": "profile_supervisor_only", "key": key})
        text = str(value or "").strip()
        if len(text) > MAX_PROFILE_VALUE:
            raise Invalid({"code": "profile_too_long", "key": key})
        if key == "badge_no" and text and not _BADGE.match(text):
            raise Invalid({"code": "badge_invalid", "key": key})
        out[key] = text
    return out
