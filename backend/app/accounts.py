"""ASHA accounts by email: supervisor pre-registration, one-time codes (OTP) by email, sign-up and forgotten
password. Login itself is by login ID + password only.

Flow (one code per flow):
  sign up:  email (must be pre-registered by a supervisor, no account yet) -> code -> login ID + password + confirm
  forgot:   email -> code -> new password + confirm -> "password changed" email

Safety: codes are 6 random digits, stored only as an HMAC, valid OTP_TTL_S (300 s), at most OTP_MAX_ATTEMPTS (5)
wrong tries, a new request cancels the previous code, OTP_RESEND_S (45 s) between sends and OTP_MAX_PER_HOUR (5)
per address. A verified code gives a short-lived, single-use ticket for the last step. Forgot-password never
reveals whether an address has an account.

Email: EMAIL_PROVIDER=smtp sends through SMTP_HOST (default Gmail, smtp.gmail.com:465, SSL) as SMTP_USER with
SMTP_PASSWORD (a Gmail App Password). EMAIL_PROVIDER=mock only writes to the server log and is refused when
APP_ENV=production. Default: smtp when SMTP_USER and SMTP_PASSWORD are set, otherwise mock.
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
import smtplib
import ssl
import time
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from typing import Any

from sqlalchemy import select

from .config import settings
from .db import AshaEmail, EmailOtp, User

log = logging.getLogger("JanVaani.accounts")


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
EMAIL = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,24}")


def normalize_email(raw: str) -> str:
    v = (raw or "").strip().lower()
    if len(v) > 254 or not EMAIL.fullmatch(v) or ".." in v:
        raise AccountError("email_invalid")
    return v


def masked(email: str) -> str:
    """'kavita.pawar@gmail.com' -> 'k***r@gmail.com' (for screens and logs)."""
    local, _, domain = email.partition("@")
    return (local[0] + "***" + (local[-1] if len(local) > 1 else "") + "@" + domain) if local else email


LOGIN_ID = re.compile(r"[a-z][a-z0-9._-]{2,31}")
RESERVED = {"admin", "root", "supervisor", "asha", "system", "JanVaani", "support", "null", "test"}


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
          "admin123", "india123", "india@123", "asha1234", "asha@123", "JanVaani1", "sunita123", "letmein1",
          "football1", "monkey123", "dragon123", "sunshine1", "princess1", "baseball1", "trustno1", "1q2w3e4r",
          "zaq12wsx", "123qwe123", "qwe12345", "pass1234", "pass@123", "test1234", "changeme1"}


def password_problems(pw: str, login_id: str = "", email: str = "") -> list[str]:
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
    if low in COMMON or re.fullmatch(r"(.)\1{7,}", pw) or low.rstrip("!@#$.") in COMMON:
        problems.append("pw_common")
    local = email.partition("@")[0].lower()
    if (login_id and login_id.lower() in low) or (len(local) >= 4 and local in low):
        problems.append("pw_personal")
    return problems


def check_password(pw: str, confirm: str, login_id: str = "", email: str = "") -> None:
    problems = password_problems(pw, login_id, email)
    if problems:
        raise AccountError("password_weak", problems=problems)
    if pw != confirm:
        raise AccountError("password_mismatch")


# ------------------------------------------------------------------ email
OUTBOX: list[dict[str, str]] = []  # mock provider: kept in memory for tests (never in production)


def email_provider() -> str:
    chosen = os.environ.get("EMAIL_PROVIDER", "").strip().lower()
    if chosen:
        return chosen
    return "smtp" if os.environ.get("SMTP_USER") and os.environ.get("SMTP_PASSWORD") else "mock"


def send_email(to: str, subject: str, text: str) -> None:
    provider = email_provider()
    if provider == "mock":
        if os.environ.get("APP_ENV", "development") == "production":
            raise AccountError("email_unavailable", 503)  # never "send" real codes to a log in production
        OUTBOX.append({"to": to, "subject": subject, "text": text})
        log.warning("[mock email] to %s: %s", masked(to), subject)
        return
    if provider != "smtp":
        raise AccountError("email_unavailable", 503)
    user, password = os.environ.get("SMTP_USER", ""), os.environ.get("SMTP_PASSWORD", "")
    host, port = os.environ.get("SMTP_HOST", "smtp.gmail.com"), _int("SMTP_PORT", 465)
    msg = EmailMessage()
    msg["From"] = os.environ.get("SMTP_FROM") or f"JanVaani <{user}>"
    msg["To"], msg["Subject"] = to, subject
    msg.set_content(text)
    try:
        if port == 465:
            with smtplib.SMTP_SSL(host, port, context=ssl.create_default_context(), timeout=15) as s:
                s.login(user, password)
                s.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=15) as s:
                s.starttls(context=ssl.create_default_context())
                s.login(user, password)
                s.send_message(msg)
    except (smtplib.SMTPException, OSError) as e:  # never log the password or the code
        log.warning("email to %s failed: %s", masked(to), type(e).__name__)
        raise AccountError("email_unavailable", 503) from None
    log.info("email sent to %s: %s", masked(to), subject.split(":")[0])


def otp_email(code: str) -> tuple[str, str]:
    minutes = OTP_TTL_S // 60
    subject = f"JanVaani: your one-time code {code}"
    text = (f"Your JanVaani one-time code is {code}. It is valid for {minutes} minutes. Do not share it with anyone.\n\n"
            f"जनवाणी: आपका एक-बार का कोड {code} है। यह {minutes} मिनट तक मान्य है। इसे किसी से साझा न करें।\n\n"
            f"जनवाणी: तुमचा एक-वेळचा कोड {code} आहे. तो {minutes} मिनिटे वैध आहे. तो कोणालाही सांगू नका.\n\n"
            "If you did not ask for this code, ignore this email.")
    return subject, text


# ------------------------------------------------------------------ OTP
def _code_hash(email: str, purpose: str, code: str) -> str:
    key = (settings.secret_key + ":otp").encode()
    return hmac.new(key, f"{email}|{purpose}|{code}".encode(), hashlib.sha256).hexdigest()


def _eligible(db: Any, email: str, purpose: str) -> bool:
    entry = db.scalar(select(AshaEmail).where(AshaEmail.email == email))
    if purpose == "signup":
        if not entry:
            raise AccountError("email_not_registered", 403)
        if entry.user_id:
            raise AccountError("email_has_account", 409)
        return True
    return bool(entry and entry.user_id)  # reset: only addresses with an account (silently otherwise)


def request_otp(db: Any, raw_email: str, purpose: str) -> dict[str, Any]:
    if purpose not in PURPOSES:
        raise AccountError("bad_request")
    email = normalize_email(raw_email)
    if not _eligible(db, email, purpose):
        return {"sent": True, "resend_after": OTP_RESEND_S, "email": masked(email)}  # no account: same answer
    recent = db.scalars(select(EmailOtp).where(EmailOtp.email == email, EmailOtp.purpose == purpose,
                                               EmailOtp.created_at > now() - timedelta(hours=1))
                        .order_by(EmailOtp.id.desc())).all()
    if recent and (now() - _aware(recent[0].created_at)).total_seconds() < OTP_RESEND_S:
        wait = OTP_RESEND_S - int((now() - _aware(recent[0].created_at)).total_seconds())
        raise AccountError("otp_wait", 429, wait=max(1, wait))
    if len(recent) >= OTP_MAX_PER_HOUR:
        raise AccountError("otp_too_many", 429)
    code = f"{secrets.randbelow(10**6):06d}"
    send_email(email, *otp_email(code))  # first: a failed send leaves the previous code valid
    for old in recent:  # a new code cancels the previous one
        if old.used_at is None:
            old.used_at = now()
    db.add(EmailOtp(email=email, purpose=purpose, code_hash=_code_hash(email, purpose, code),
                    expires_at=now() + timedelta(seconds=OTP_TTL_S)))
    db.commit()
    out = {"sent": True, "resend_after": OTP_RESEND_S, "email": masked(email)}
    if os.environ.get("OTP_DEV_ECHO") == "true" and os.environ.get("APP_ENV", "development") != "production":
        out["dev_code"] = code  # development/testing only: never in production
    return out


def verify_otp(db: Any, raw_email: str, purpose: str, code: str) -> str:
    """Checks the code and returns a single-use ticket for the final step."""
    email = normalize_email(raw_email)
    otp = db.scalar(select(EmailOtp).where(EmailOtp.email == email, EmailOtp.purpose == purpose, EmailOtp.used_at.is_(None))
                    .order_by(EmailOtp.id.desc()))
    if not otp or _aware(otp.expires_at) < now():
        raise AccountError("otp_expired", 400)
    if otp.attempts >= OTP_MAX_ATTEMPTS:
        raise AccountError("otp_locked", 429)
    if not hmac.compare_digest(otp.code_hash, _code_hash(email, purpose, re.sub(r"\D", "", code or ""))):
        otp.attempts += 1
        db.commit()
        left = OTP_MAX_ATTEMPTS - otp.attempts
        raise AccountError("otp_locked" if left <= 0 else "otp_wrong", 400, attempts_left=max(0, left))
    otp.verified_at = now()
    db.commit()
    return _ticket({"otp": otp.id, "email": email, "purpose": purpose})


# ------------------------------------------------------------------ tickets (verified address, for the last step)
def _ticket_key() -> bytes:
    return (settings.secret_key + ":otp-ticket").encode()  # never valid as a login token


def _ticket(data: dict[str, Any]) -> str:
    body = base64.urlsafe_b64encode(json.dumps({**data, "exp": int(time.time()) + TICKET_TTL_S}).encode()).decode()
    sig = hmac.new(_ticket_key(), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def use_ticket(db: Any, ticket: str, purpose: str) -> tuple[EmailOtp, str]:
    try:
        body, sig = ticket.split(".", 1)
        if not hmac.compare_digest(sig, hmac.new(_ticket_key(), body.encode(), hashlib.sha256).hexdigest()):
            raise ValueError
        data = json.loads(base64.urlsafe_b64decode(body))
    except Exception:  # noqa: BLE001
        raise AccountError("ticket_invalid", 400) from None
    if data.get("purpose") != purpose or data.get("exp", 0) < time.time():
        raise AccountError("ticket_invalid", 400)
    otp = db.get(EmailOtp, data.get("otp"))
    if not otp or otp.used_at is not None or otp.verified_at is None or otp.email != data.get("email"):
        raise AccountError("ticket_invalid", 400)  # single use
    return otp, otp.email


# ------------------------------------------------------------------ final steps
def password_version(user: User) -> int:
    return int((user.profile or {}).get("pw_version", 0))


def signup(db: Any, ticket: str, login_id: str, password: str, confirm: str) -> User:
    from .db import hash_password

    otp, email = use_ticket(db, ticket, "signup")
    entry = db.scalar(select(AshaEmail).where(AshaEmail.email == email))
    if not entry or entry.user_id:
        raise AccountError("email_has_account", 409)
    login_id = check_login_id(login_id)
    if db.scalar(select(User).where(User.username == login_id)):
        raise AccountError("login_id_taken", 409)
    check_password(password, confirm, login_id, email)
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

    otp, email = use_ticket(db, ticket, "reset")
    entry = db.scalar(select(AshaEmail).where(AshaEmail.email == email))
    user = db.get(User, entry.user_id) if entry and entry.user_id else None
    if not user:
        raise AccountError("ticket_invalid", 400)
    check_password(password, confirm, user.username, email)
    user.password_hash = hash_password(password)
    user.profile = {**(user.profile or {}), "pw_version": password_version(user) + 1}  # logs out other devices
    otp.used_at = now()
    db.commit()
    try:
        send_email(email, "JanVaani: your password was changed",
                   "Your JanVaani password was just changed. If this was not you, contact your supervisor.\n\n"
                   "आपका जनवाणी पासवर्ड अभी बदला गया। अगर यह आपने नहीं किया, तो अपने पर्यवेक्षक से संपर्क करें।\n\n"
                   "तुमचा जनवाणी पासवर्ड आत्ताच बदलला. हे तुम्ही केले नसल्यास तुमच्या पर्यवेक्षकांशी संपर्क साधा.")
    except AccountError:
        log.warning("password-changed email could not be sent to %s", masked(email))
    return user
