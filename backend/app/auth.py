"""Minimal signed bearer tokens (HMAC-SHA256) and role checks. No secrets ever go to the browser except the token."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any

from fastapi import Depends, Header, HTTPException

from .config import settings
from .db import User, get_db

TOKEN_TTL = 12 * 3600


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def make_token(user: User) -> str:
    pv = int((user.profile or {}).get("pw_version", 0))  # a password reset invalidates older tokens
    body = _b64(json.dumps({"uid": user.id, "role": user.role, "pv": pv, "exp": int(time.time()) + TOKEN_TTL}).encode())
    sig = _b64(hmac.new(settings.secret_key.encode(), body.encode(), hashlib.sha256).digest())
    return f"{body}.{sig}"


def read_token(token: str) -> dict[str, Any] | None:
    try:
        body, sig = token.split(".", 1)
        good = _b64(hmac.new(settings.secret_key.encode(), body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, good):
            return None
        data = json.loads(_unb64(body))
        return data if data["exp"] > time.time() else None
    except Exception:
        return None


def user_from_token(token: str | None) -> User | None:
    data = read_token(token or "")
    if not data or "uid" not in data:
        return None
    with get_db() as db:
        user = db.get(User, data["uid"])
    if user is None or int(data.get("pv", 0)) != int((user.profile or {}).get("pw_version", 0)):
        return None  # password changed since this token was issued
    return user


def current_user(authorization: str | None = Header(default=None)) -> User:
    token = (authorization or "").removeprefix("Bearer ").strip()
    user = user_from_token(token)
    if user is None:
        raise HTTPException(status_code=401, detail="Not logged in")
    return user


def require_role(*roles: str):
    def dep(user: User = Depends(current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(status_code=403, detail="Not allowed for this role")
        return user
    return dep


def user_public(user: User) -> dict[str, Any]:
    return {"id": user.id, "username": user.username, "role": user.role, "full_name": user.full_name,
            "profile": {k: v for k, v in (user.profile or {}).items() if k != "google_sub"}}  # Google's ID stays here
