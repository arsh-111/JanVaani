"""Sign-in (password, Google), sign-up and password reset by email code, the allowed-email list, sign-in activity."""
from __future__ import annotations

import hmac
import os
import time
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import RedirectResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from .common import utc_iso
from .. import accounts, google_auth
from ..auth import current_user, make_token, require_role, user_public
from ..db import AshaEmail, AuditLog, User, audit, get_db, verify_password
from ..services.worker import clean_profile

router = APIRouter()


class LoginIn(BaseModel):
    username: str
    password: str


@router.post("/api/auth/login")
def login(body: LoginIn) -> dict[str, Any]:
    """Login ID + password only (not the email address). 5 wrong passwords in 15 min lock that ID for 15 min."""
    login_id = body.username.strip().lower()
    fails = [t for t in _login_fails.get(login_id, []) if t > time.time() - 900]
    _login_fails[login_id] = fails
    if len(fails) >= 5:
        raise HTTPException(status_code=429, detail={"code": "login_locked", "wait": int(fails[0] + 900 - time.time())})
    with get_db() as db:
        user = db.scalar(select(User).where(User.username == login_id))
        if not user or not verify_password(body.password, user.password_hash):
            fails.append(time.time())
            audit(db, "login_failed", None, username=login_id[:64])
            raise HTTPException(status_code=401, detail="Wrong username or password")
        _login_fails.pop(login_id, None)
        audit(db, "login", user.id)
        return {"token": make_token(user), "user": user_public(user)}


_login_fails: dict[str, list[float]] = {}


_otp_ip: dict[str, list[float]] = {}


class OtpIn(BaseModel):
    email: str
    purpose: str  # signup | reset


class OtpVerifyIn(OtpIn):
    code: str


class SignupIn(BaseModel):
    ticket: str
    login_id: str
    password: str
    confirm: str


class ResetIn(BaseModel):
    ticket: str
    password: str
    confirm: str


@router.post("/api/auth/otp")
def auth_otp(body: OtpIn, request: Request) -> dict[str, Any]:
    ip = request.client.host if request.client else "?"
    hits = [t for t in _otp_ip.get(ip, []) if t > time.time() - 3600]
    if len(hits) >= int(os.environ.get("OTP_MAX_PER_IP_HOUR", "30")):
        raise accounts.AccountError("otp_too_many", 429)
    _otp_ip[ip] = hits + [time.time()]
    with get_db() as db:
        out = accounts.request_otp(db, body.email, body.purpose)
        audit(db, "otp_requested", None, purpose=body.purpose, email=out["email"])
    return out


@router.post("/api/auth/otp/verify")
def auth_otp_verify(body: OtpVerifyIn) -> dict[str, Any]:
    with get_db() as db:
        return {"ticket": accounts.verify_otp(db, body.email, body.purpose, body.code)}


@router.post("/api/auth/signup")
def auth_signup(body: SignupIn) -> dict[str, Any]:
    with get_db() as db:
        user = accounts.signup(db, body.ticket, body.login_id, body.password, body.confirm)
        audit(db, "signup", user.id)
        return {"ok": True, "login_id": user.username}


@router.post("/api/auth/password-reset")
def auth_password_reset(body: ResetIn) -> dict[str, Any]:
    with get_db() as db:
        user = accounts.reset_password(db, body.ticket, body.password, body.confirm)
        audit(db, "password_reset", user.id)
        return {"ok": True}


@router.get("/api/auth/providers")
def auth_providers() -> dict[str, Any]:
    return {"google": google_auth.enabled()}


def _google_back(**fragment: str) -> RedirectResponse:
    """Back to the app, with the outcome in the #fragment (never sent to any server)."""
    r = RedirectResponse("/#" + urlencode({f"google_{k}": v for k, v in fragment.items()}), status_code=302)
    r.delete_cookie(google_auth.COOKIE, path=google_auth.COOKIE_PATH)
    r.headers["Cache-Control"] = "no-store"
    return r


@router.get("/api/auth/google/start")
def google_start(request: Request) -> Response:
    try:
        url, flow = google_auth.start(request.headers.get("host"))
    except google_auth.GoogleError as e:
        return _google_back(error=e.code)
    r = RedirectResponse(url, status_code=302)
    r.set_cookie(google_auth.COOKIE, flow, max_age=google_auth.FLOW_TTL_S, path=google_auth.COOKIE_PATH, httponly=True,
                 secure=google_auth.redirect_uri(request.headers.get("host")).startswith("https://"), samesite="lax")
    r.headers["Cache-Control"] = "no-store"
    return r


@router.get("/api/auth/google/callback")
def google_callback(request: Request, code: str | None = Query(default=None, max_length=2048),
                    state: str | None = Query(default=None, max_length=256),
                    error: str | None = Query(default=None, max_length=256)) -> Response:
    flow = google_auth.flow_from_cookie(request.cookies.get(google_auth.COOKIE))
    if not flow:
        return _google_back(error="google_expired")
    if error:
        return _google_back(error="google_cancelled")
    if not code or not state or not hmac.compare_digest(state, flow["state"]):
        return _google_back(error="google_expired")
    try:
        who = google_auth.identity(code, flow)
        with get_db() as db:
            try:
                user, created = google_auth.user_for(db, who)
            except google_auth.GoogleError:
                audit(db, "google_login_denied", None, email=accounts.masked(who["email"]))
                raise
            if created:
                audit(db, "google_signup", user.id)
            return _google_back(code=google_auth.issue_code(user.id))
    except google_auth.GoogleError as e:
        return _google_back(error=e.code)


class GoogleCodeIn(BaseModel):
    code: str = Field(max_length=128)


@router.post("/api/auth/google/exchange")
def google_exchange(body: GoogleCodeIn) -> dict[str, Any]:
    uid = google_auth.redeem_code(body.code)
    with get_db() as db:
        user = db.get(User, uid) if uid else None
        if not user or user.role != "asha":
            raise HTTPException(status_code=401, detail={"code": "google_expired"})
        audit(db, "google_login", user.id)
        return {"token": make_token(user), "user": user_public(user)}


class AshaEmailIn(BaseModel):
    email: str
    full_name: str
    village: str | None = None
    phc: str | None = None
    sub_centre: str | None = None
    block: str | None = None
    district: str | None = None
    badge_no: str | None = None


def _email_row(e: AshaEmail, users: dict[int, str], google: set[int] | None = None) -> dict[str, Any]:
    return {"id": e.id, "email": e.email, "full_name": e.full_name, "profile": e.profile or {},
            "login_id": users.get(e.user_id) if e.user_id else None, "registered": bool(e.user_id),
            "google": bool(e.user_id and e.user_id in (google or set())),
            "created_at": e.created_at.isoformat() if e.created_at else None}


@router.get("/api/asha-emails")
def list_asha_emails(user: User = Depends(require_role("supervisor"))) -> list[dict[str, Any]]:
    with get_db() as db:
        everyone = db.scalars(select(User)).all()
        users = {u.id: u.username for u in everyone}
        google = {u.id for u in everyone if (u.profile or {}).get("google_sub")}
        return [_email_row(e, users, google) for e in db.scalars(select(AshaEmail).order_by(AshaEmail.id.desc())).all()]


@router.post("/api/asha-emails", status_code=201)
def add_asha_email(body: AshaEmailIn, user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    email = accounts.normalize_email(body.email)
    name = body.full_name.strip()
    if not 2 <= len(name) <= 120:
        raise accounts.AccountError("name_invalid")
    profile = {k: v for k, v in clean_profile(body.model_dump(include={"village", "phc", "sub_centre", "block", "district",
                                                                       "badge_no"}), supervisor=True).items() if v}
    with get_db() as db:
        if db.scalar(select(AshaEmail).where(AshaEmail.email == email)):
            raise accounts.AccountError("email_exists", 409)
        e = AshaEmail(email=email, full_name=name, profile=profile, invited_by=user.id)
        db.add(e)
        db.commit()
        audit(db, "asha_email_added", user.id, email=accounts.masked(email))
        return _email_row(e, {})


@router.delete("/api/asha-emails/{entry_id}", status_code=204)
def remove_asha_email(entry_id: int, user: User = Depends(require_role("supervisor"))) -> Response:
    with get_db() as db:
        e = db.get(AshaEmail, entry_id)
        if not e:
            raise HTTPException(status_code=404, detail="Not found")
        if e.user_id:
            raise accounts.AccountError("email_has_account", 409)  # an ASHA with an account is not removed here
        db.delete(e)
        db.commit()
        audit(db, "asha_email_removed", user.id, email=accounts.masked(e.email))
    return Response(status_code=204)


@router.get("/api/auth/me")
def me(user: User = Depends(current_user)) -> dict[str, Any]:
    return user_public(user)


def _merge(profile: dict[str, Any] | None, changes: dict[str, str]) -> dict[str, Any]:
    out = {**(profile or {}), **changes}
    return {k: v for k, v in out.items() if v != ""}  # an emptied detail is removed, not stored blank


@router.patch("/api/auth/me/profile")
def edit_my_profile(body: dict[str, Any], user: User = Depends(current_user)) -> dict[str, Any]:
    """My details (Settings). Badge number and district are set by a supervisor (403 here)."""
    changes = clean_profile(body, supervisor=user.role == "supervisor")
    with get_db() as db:
        u = db.get(User, user.id)
        u.profile = _merge(u.profile, changes)
        db.commit()
        audit(db, "profile_edited", user.id, keys=sorted(changes))  # which details, never their values
        return user_public(u)


@router.patch("/api/asha-emails/{entry_id}/profile")
def edit_worker_profile(entry_id: int, body: dict[str, Any],
                        user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    """A supervisor sets a team member's details, badge number and district included. Reaches their account
    too once they have signed up."""
    changes = clean_profile(body, supervisor=True)
    with get_db() as db:
        e = db.get(AshaEmail, entry_id)
        if not e:
            raise HTTPException(status_code=404, detail="Not found")
        e.profile = _merge(e.profile, changes)
        if e.user_id and (u := db.get(User, e.user_id)):
            u.profile = _merge(u.profile, changes)
        db.commit()
        audit(db, "profile_edited", user.id, keys=sorted(changes), entry=e.id)
        everyone = db.scalars(select(User)).all()
        return _email_row(e, {u.id: u.username for u in everyone})


LOGIN_METHODS = {"login": "password", "google_login": "google"}


@router.get("/api/audit/logins")
def audit_logins(user: User = Depends(require_role("supervisor"))) -> list[dict[str, Any]]:
    """Who signed in, how (Google or login ID + password) and when: the supervisor's Activity screen, newest first."""
    with get_db() as db:
        rows = db.execute(select(AuditLog, User).join(User, AuditLog.user_id == User.id)
                          .where(AuditLog.action.in_(tuple(LOGIN_METHODS))).order_by(AuditLog.id.desc()).limit(200)).all()
        return [{"id": a.id, "name": u.full_name or u.username, "login_id": u.username, "role": u.role,
                 "method": LOGIN_METHODS[a.action], "at": utc_iso(a.created_at)} for a, u in rows]


@router.get("/api/audit")
def audit_list(user: User = Depends(require_role("supervisor"))) -> list[dict[str, Any]]:
    with get_db() as db:
        rows = db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(200)).all()
        return [{"id": r.id, "user_id": r.user_id, "action": r.action, "record_id": r.record_id, "detail": r.detail,
                 "created_at": r.created_at.isoformat()} for r in rows]
