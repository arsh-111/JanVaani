"""Sign in with Google for ASHAs (OpenID Connect, Authorization Code flow with PKCE, state and nonce).

The browser only ever talks to our own domain and to Google's sign-in page: no Google script in the app, and the
client secret stays on this server. Only addresses a supervisor registered (asha_emails) may sign in; supervisors
never sign in with Google. The JanVaani token is never put in a URL: the callback hands back a one-time code
(60 s, single use) that the app or the extension swaps for the token with a POST.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from typing import Any
from urllib.parse import urlencode

import httpx
from sqlalchemy import select

from . import accounts
from .config import settings
from .db import AshaEmail, User

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
ISSUERS = {"https://accounts.google.com", "accounts.google.com"}
FLOW_TTL_S = 600
CODE_TTL_S = 60
COOKIE = "jv_google"
COOKIE_PATH = "/api/auth/google"
# The extension's fixed ID (from the public "key" in extensions/browser/static/manifest.json).
DEFAULT_EXTENSION_IDS = "admccjkmockfdflocgggjfgdacdodkdf"
EXT_ID = re.compile(r"[a-p]{32}")


class GoogleError(Exception):
    """`code` goes back to the app / extension, which shows it in the person's language."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def client_id() -> str:
    return os.environ.get("GOOGLE_CLIENT_ID", "").strip()


def client_secret() -> str:
    return os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()


def enabled() -> bool:
    return bool(client_id() and client_secret())


def redirect_uri() -> str:
    return os.environ.get("GOOGLE_REDIRECT_URI", "").strip() or "http://localhost:8080/api/auth/google/callback"


def extension_ids() -> set[str]:
    raw = os.environ.get("GOOGLE_EXTENSION_IDS", DEFAULT_EXTENSION_IDS)
    return {x.strip() for x in raw.split(",") if EXT_ID.fullmatch(x.strip())}


def return_to(ext: str | None) -> str:
    """Where the callback sends the person: the app ("") or an allowed extension's chromiumapp.org page."""
    if not ext:
        return ""
    if ext not in extension_ids():
        raise GoogleError("google_bad_client")
    return f"https://{ext}.chromiumapp.org/"


# ------------------------------------------------------------------ signed flow cookie (state, nonce, PKCE verifier)
def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _key() -> bytes:
    return (settings.secret_key + ":google-flow").encode()  # never valid as a login token or OTP ticket


def _seal(data: dict[str, Any]) -> str:
    body = _b64(json.dumps(data).encode())
    return f"{body}.{_b64(hmac.new(_key(), body.encode(), hashlib.sha256).digest())}"


def _open(value: str) -> dict[str, Any] | None:
    try:
        body, sig = value.split(".", 1)
        if not hmac.compare_digest(sig, _b64(hmac.new(_key(), body.encode(), hashlib.sha256).digest())):
            return None
        data = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        return data if data.get("exp", 0) > time.time() else None
    except Exception:  # noqa: BLE001
        return None


def start(ext: str | None) -> tuple[str, str]:
    """-> (Google sign-in URL, flow cookie value)."""
    if not enabled():
        raise GoogleError("google_disabled")
    flow = {"state": secrets.token_urlsafe(24), "nonce": secrets.token_urlsafe(24), "verifier": secrets.token_urlsafe(48),
            "ret": return_to(ext), "exp": int(time.time()) + FLOW_TTL_S}
    challenge = _b64(hashlib.sha256(flow["verifier"].encode()).digest())
    url = AUTH_URL + "?" + urlencode({
        "client_id": client_id(), "redirect_uri": redirect_uri(), "response_type": "code", "scope": "openid email profile",
        "state": flow["state"], "nonce": flow["nonce"], "code_challenge": challenge, "code_challenge_method": "S256",
        "prompt": "select_account"})
    return url, _seal(flow)


def flow_from_cookie(cookie: str | None) -> dict[str, Any] | None:
    return _open(cookie or "")


def _claims(id_token: str) -> dict[str, Any]:
    # The ID token comes straight from Google's token endpoint over TLS, authenticated with our client secret, so its
    # signature need not be checked again (OpenID Connect Core 3.1.3.7); every claim below still is.
    try:
        payload = id_token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except Exception:  # noqa: BLE001
        raise GoogleError("google_failed") from None


def identity(code: str, flow: dict[str, Any]) -> dict[str, Any]:
    """Swap Google's code for the person's verified identity: {"sub", "email", "name"}."""
    try:
        r = httpx.post(TOKEN_URL, timeout=10, data={
            "code": code, "client_id": client_id(), "client_secret": client_secret(), "redirect_uri": redirect_uri(),
            "grant_type": "authorization_code", "code_verifier": flow["verifier"]})
    except httpx.HTTPError:
        raise GoogleError("google_failed") from None
    if r.status_code != 200 or "id_token" not in r.json():
        raise GoogleError("google_failed")
    c = _claims(r.json()["id_token"])
    if (c.get("iss") not in ISSUERS or c.get("aud") != client_id() or int(c.get("exp", 0)) < time.time()
            or not hmac.compare_digest(str(c.get("nonce", "")), flow["nonce"]) or not c.get("sub")):
        raise GoogleError("google_failed")
    if c.get("email_verified") is not True or not c.get("email"):
        raise GoogleError("google_not_registered")
    return {"sub": str(c["sub"]), "email": str(c["email"]).strip().lower(), "name": str(c.get("name") or "")}


# ------------------------------------------------------------------ who may sign in
def _login_id(db: Any, email: str) -> str:
    base = re.sub(r"[^a-z0-9._-]", "", email.split("@")[0].lower())
    base = re.sub(r"^[^a-z]+", "", base)[:28]
    if len(base) < 3 or base in accounts.RESERVED:
        base = ("asha" + base)[:28]
    name, n = base, 1
    while db.scalar(select(User).where(User.username == name)):
        n += 1
        name = f"{base}{n}"
    return name


def user_for(db: Any, who: dict[str, Any]) -> tuple[User, bool]:
    """The ASHA for this Google identity -> (user, created). Only supervisor-registered addresses; never a supervisor."""
    from .db import hash_password

    entry = db.scalar(select(AshaEmail).where(AshaEmail.email == who["email"]))
    if not entry:
        raise GoogleError("google_not_registered")
    if entry.user_id:
        user = db.get(User, entry.user_id)
        if not user or user.role != "asha":
            raise GoogleError("google_not_registered")
        bound = (user.profile or {}).get("google_sub")
        if bound and bound != who["sub"]:
            raise GoogleError("google_not_registered")  # the address now belongs to a different Google account
        if not bound:
            user.profile = {**(user.profile or {}), "google_sub": who["sub"]}
            db.commit()
        return user, False
    # first sign-in: Google has proved the address, so the account is made from the supervisor's entry. Its password
    # is random and unknown; "Forgot password" (email code) sets a real one if she ever wants it.
    user = User(username=_login_id(db, who["email"]), password_hash=hash_password(secrets.token_urlsafe(32)), role="asha",
                full_name=entry.full_name,
                profile={"name": entry.full_name, **(entry.profile or {}), "pw_version": 0, "google_sub": who["sub"]})
    db.add(user)
    db.flush()
    entry.user_id = user.id
    db.commit()
    return user, True


# ------------------------------------------------------------------ one-time codes (callback -> app / extension)
# shortcut: kept in this process's memory (single backend instance); move to the database for several instances
_codes: dict[str, tuple[int, float]] = {}


def issue_code(user_id: int) -> str:
    now = time.time()
    for k in [k for k, (_, exp) in _codes.items() if exp < now]:
        del _codes[k]
    code = secrets.token_urlsafe(32)
    _codes[hashlib.sha256(code.encode()).hexdigest()] = (user_id, now + CODE_TTL_S)
    return code


def redeem_code(code: str) -> int | None:
    hit = _codes.pop(hashlib.sha256(code.encode()).hexdigest(), None)  # single use, even when expired
    return hit[0] if hit and hit[1] >= time.time() else None
