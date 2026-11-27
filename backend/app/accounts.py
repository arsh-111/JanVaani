"""ASHA accounts by mobile number: supervisor pre-registration, one-time codes (OTP) by SMS, sign-up and
forgotten password.

Flow (one OTP per flow):
  sign up:  phone (must be pre-registered by a supervisor, no account yet) -> OTP -> login ID + password + confirm
  forgot:   phone -> OTP -> new password + confirm -> "password changed" SMS
Login is by login ID + password only.

Safety: codes are 6 random digits, stored only as an HMAC, valid OTP_TTL_S (300 s), at most OTP_MAX_ATTEMPTS (5)
wrong tries, a new request cancels the previous code, OTP_RESEND_S (45 s) between sends and OTP_MAX_PER_HOUR (5)
per number. A verified code gives a short-lived, single-use ticket for the last step. Forgot-password never reveals
whether a number has an account. SMS goes through SMS_PROVIDER (mock: written to the server log only, and refused
when APP_ENV=production).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select

from .config import settings
from .db import AshaPhone, OtpCode, User

log = logging.getLogger("janwani.accounts")


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


OTP_TTL_S = _int("OTP_TTL_S", 300)
OTP_RESEND_S = _int("OTP_RESEND_S", 45)
OTP_MAX_ATTEMPTS = _int("OTP_MAX_ATTEMPTS", 5)
OTP_MAX_PER_HOUR = _int("OTP_MAX_PER_HOUR", 5)
TICKET_TTL_S = 600
PURPOSES = ("signup", "reset")


class AccountError(Exception):
    """A user-facing problem: `code` is translated by the app; `status` is the HTTP status."""

    def __init__(self, code: str, status: int = 400, **info: Any) -> None:
        super().__init__(code)
        self.code, self.status, self.info = code, status, info


def now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


# ------------------------------------------------------------------ rules
def normalize_phone(raw: str) -> str:
    """Indian mobile number -> '+91XXXXXXXXXX' (accepts spaces, dashes, 0 / 91 / +91 prefixes)."""
    digits = re.sub(r"\D", "", raw or "")
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if not re.fullmatch(r"[6-9]\d{9}", digits):
        raise AccountError("phone_invalid")
    return "+91" + digits


def masked(phone: str) -> str:
    return phone[:3] + "XXXXXX" + phone[-4:]


LOGIN_ID = re.compile(r"[a-z][a-z0-9._-]{2,31}")
RESERVED = {"admin", "root", "supervisor", "asha", "system", "janwani", "support", "null", "test"}


def check_login_id(raw: str) -> str:
    v = (raw or "").strip().lower()
    if not LOGIN_ID.fullmatch(v):
        raise AccountError("login_id_invalid")
    if v in RESERVED:
        raise AccountError("login_id_taken")
    return v


# A small list of the most common passwords (and patterns built from them) that are always rejected.
COMMON = {"password", "password1", "password123", "passw0rd", "12345678", "123456789", "1234567890", "qwerty123",
          "qwertyuiop", "11111111", "00000000", "abc12345", "abcd1234", "iloveyou", "welcome1", "welcome123",
          "admin123", "india123", "india@123", "asha1234", "asha@123", "janwani1", "sunita123", "letmein1",
          "football1", "monkey123", "dragon123", "sunshine1", "princess1", "baseball1", "trustno1", "1q2w3e4r",
          "zaq12wsx", "123qwe123", "qwe12345", "pass1234", "pass@123", "test1234", "changeme1"}


def password_problems(pw: str, login_id: str = "", phone: str = "") -> list[str]:
    """Codes for every rule the password breaks (empty = acceptable). Shown live in the app as a checklist."""
    problems = []
    if len(pw) < 8:
        problems.append("pw_short")
    if len(pw) > 128:
        problems.append("pw_long")
    if not re.search(r"[A-Za-z]", pw):
        problems.append("pw_letter")
    if not re.search(r"\d", pw):
        problems.append("pw_digit")
    low = pw.lower()
    digits = re.sub(r"\D", "", phone)[-10:]
    if low in COMMON or re.fullmatch(r"(.)\1{7,}", pw) or low.rstrip("!@#$.") in COMMON:
        problems.append("pw_common")
    if (login_id and login_id.lower() in low) or (digits and digits[-6:] in pw):
        problems.append("pw_personal")
    return problems


def check_password(pw: str, confirm: str, login_id: str = "", phone: str = "") -> None:
    problems = password_problems(pw, login_id, phone)
    if problems:
        raise AccountError("password_weak", problems=problems)
    if pw != confirm:
        raise AccountError("password_mismatch")


# ------------------------------------------------------------------ SMS
def send_sms(phone: str, text: str) -> None:
    provider = os.environ.get("SMS_PROVIDER", "mock").strip().lower()
    if provider == "mock":
        if os.environ.get("APP_ENV", "development") == "production":
            raise AccountError("sms_unavailable", 503)  # never "send" real codes to a log in production
        log.warning("[mock SMS] to %s: %s", masked(phone), text)
        return
    raise AccountError("sms_unavailable", 503)  # real providers (e.g. MSG91, Twilio) plug in here


def otp_message(code: str) -> str:
    return f"Janwani: your one-time code is {code}. It is valid for {OTP_TTL_S // 60} minutes. Do not share it."


# ------------------------------------------------------------------ OTP
def _code_hash(phone: str, purpose: str, code: str) -> str:
    key = (settings.secret_key + ":otp").encode()
    return hmac.new(key, f"{phone}|{purpose}|{code}".encode(), hashlib.sha256).hexdigest()


def _eligible(db: Any, phone: str, purpose: str) -> bool:
    entry = db.scalar(select(AshaPhone).where(AshaPhone.phone == phone))
    if purpose == "signup":
        if not entry:
            raise AccountError("phone_not_registered", 403)
        if entry.user_id:
            raise AccountError("phone_has_account", 409)
        return True
    return bool(entry and entry.user_id)  # reset: only numbers with an account (silently otherwise)


def request_otp(db: Any, raw_phone: str, purpose: str) -> dict[str, Any]:
    if purpose not in PURPOSES:
        raise AccountError("bad_request")
    phone = normalize_phone(raw_phone)
    if not _eligible(db, phone, purpose):
        return {"sent": True, "resend_after": OTP_RESEND_S, "phone": masked(phone)}  # no account: same answer
    recent = db.scalars(select(OtpCode).where(OtpCode.phone == phone, OtpCode.purpose == purpose,
                                              OtpCode.created_at > now() - timedelta(hours=1))
                        .order_by(OtpCode.id.desc())).all()
    if recent and (now() - _aware(recent[0].created_at)).total_seconds() < OTP_RESEND_S:
        wait = OTP_RESEND_S - int((now() - _aware(recent[0].created_at)).total_seconds())
        raise AccountError("otp_wait", 429, wait=max(1, wait))
    if len(recent) >= OTP_MAX_PER_HOUR:
        raise AccountError("otp_too_many", 429)
    for old in recent:  # a new code cancels the previous one
        if old.used_at is None:
            old.used_at = now()
    code = f"{secrets.randbelow(10**6):06d}"
    db.add(OtpCode(phone=phone, purpose=purpose, code_hash=_code_hash(phone, purpose, code),
                   expires_at=now() + timedelta(seconds=OTP_TTL_S)))
    db.commit()
    send_sms(phone, otp_message(code))
    out = {"sent": True, "resend_after": OTP_RESEND_S, "phone": masked(phone)}
    if os.environ.get("OTP_DEV_ECHO") == "true" and os.environ.get("APP_ENV", "development") != "production":
        out["dev_code"] = code  # development/testing only: never in production
    return out


def verify_otp(db: Any, raw_phone: str, purpose: str, code: str) -> str:
    """Checks the code and returns a single-use ticket for the final step."""
    phone = normalize_phone(raw_phone)
    otp = db.scalar(select(OtpCode).where(OtpCode.phone == phone, OtpCode.purpose == purpose, OtpCode.used_at.is_(None))
                    .order_by(OtpCode.id.desc()))
    if not otp or _aware(otp.expires_at) < now():
        raise AccountError("otp_expired", 400)
    if otp.attempts >= OTP_MAX_ATTEMPTS:
        raise AccountError("otp_locked", 429)
    if not hmac.compare_digest(otp.code_hash, _code_hash(phone, purpose, re.sub(r"\D", "", code or ""))):
        otp.attempts += 1
        db.commit()
        left = OTP_MAX_ATTEMPTS - otp.attempts
        raise AccountError("otp_locked" if left <= 0 else "otp_wrong", 400, attempts_left=max(0, left))
    otp.verified_at = now()
    db.commit()
    return _ticket({"otp": otp.id, "phone": phone, "purpose": purpose})


# ------------------------------------------------------------------ tickets (verified phone, for the last step)
def _ticket_key() -> bytes:
    return (settings.secret_key + ":otp-ticket").encode()  # never valid as a login token


def _ticket(data: dict[str, Any]) -> str:
    body = base64.urlsafe_b64encode(json.dumps({**data, "exp": int(time.time()) + TICKET_TTL_S}).encode()).decode()
    sig = hmac.new(_ticket_key(), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def use_ticket(db: Any, ticket: str, purpose: str) -> tuple[OtpCode, str]:
    try:
        body, sig = ticket.split(".", 1)
        if not hmac.compare_digest(sig, hmac.new(_ticket_key(), body.encode(), hashlib.sha256).hexdigest()):
            raise ValueError
        data = json.loads(base64.urlsafe_b64decode(body))
    except Exception:  # noqa: BLE001
        raise AccountError("ticket_invalid", 400) from None
    if data.get("purpose") != purpose or data.get("exp", 0) < time.time():
        raise AccountError("ticket_invalid", 400)
    otp = db.get(OtpCode, data.get("otp"))
    if not otp or otp.used_at is not None or otp.verified_at is None or otp.phone != data.get("phone"):
        raise AccountError("ticket_invalid", 400)  # single use
    return otp, otp.phone


# ------------------------------------------------------------------ final steps
def password_version(user: User) -> int:
    return int((user.profile or {}).get("pw_version", 0))


def signup(db: Any, ticket: str, login_id: str, password: str, confirm: str) -> User:
    from .db import hash_password

    otp, phone = use_ticket(db, ticket, "signup")
    entry = db.scalar(select(AshaPhone).where(AshaPhone.phone == phone))
    if not entry or entry.user_id:
        raise AccountError("phone_has_account", 409)
    login_id = check_login_id(login_id)
    if db.scalar(select(User).where(User.username == login_id)):
        raise AccountError("login_id_taken", 409)
    check_password(password, confirm, login_id, phone)
    user = User(username=login_id, password_hash=hash_password(password), role="asha", full_name=entry.full_name,
                profile={"name": entry.full_name, **(entry.profile or {}), "pw_version": 0})
    db.add(user)
    db.flush()
    entry.user_id = user.id
    otp.used_at = now()
    db.commit()
    return user


def reset_password(db: Any, ticket: str, password: str, confirm: str) -> User:
    from .db import hash_password

    otp, phone = use_ticket(db, ticket, "reset")
    entry = db.scalar(select(AshaPhone).where(AshaPhone.phone == phone))
    user = db.get(User, entry.user_id) if entry and entry.user_id else None
    if not user:
        raise AccountError("ticket_invalid", 400)
    check_password(password, confirm, user.username, phone)
    user.password_hash = hash_password(password)
    user.profile = {**(user.profile or {}), "pw_version": password_version(user) + 1}  # logs out other devices
    otp.used_at = now()
    db.commit()
    try:
        send_sms(phone, "Janwani: your password was changed. If this was not you, contact your supervisor.")
    except AccountError:
        log.warning("password-changed SMS could not be sent to %s", masked(phone))
    return user
