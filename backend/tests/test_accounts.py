"""Email sign-up / forgotten password: only supervisor-registered addresses, one code per flow, password rules,
login by login ID only, and the conventional protections (expiry, attempts, resend wait, single use, lockout)."""
import logging
import re
import smtplib
from datetime import timedelta

import pytest
from sqlalchemy import select

from app import accounts
from app.db import EmailOtp, User, get_db, hash_password, verify_password

from .test_integration import client, login  # noqa: F401  (fixture re-use)

EMAIL = "Kavita.Pawar@Gmail.com "
NORM = "kavita.pawar@gmail.com"


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(accounts, "OTP_RESEND_S", 0)
    accounts.OUTBOX.clear()
    from app import main

    main._login_fails.clear()
    main._otp_ip.clear()


def _code(to=NORM):
    """The code from the last email sent to `to` (mock provider)."""
    msg = [m for m in accounts.OUTBOX if m["to"] == to][-1]
    return re.search(r"\b(\d{6})\b", msg["subject"]).group(1)


def _sup(client):  # noqa: F811
    return {"Authorization": f"Bearer {login(client, 'supervisor', 'super123')}"}


def _register(client, email=EMAIL, name="Kavita Pawar"):  # noqa: F811
    r = client.post("/api/asha-emails", headers=_sup(client), json={"email": email, "full_name": name, "village": "Shivapur"})
    assert r.status_code == 201, r.text
    return r.json()


def _ticket(client, purpose, email=EMAIL):  # noqa: F811
    assert client.post("/api/auth/otp", json={"email": email, "purpose": purpose}).status_code == 200
    return client.post("/api/auth/otp/verify", json={"email": email, "purpose": purpose, "code": _code()}).json()["ticket"]


def _signup(client, login_id="kavita.p", pw="Shivapur#2026"):  # noqa: F811
    return client.post("/api/auth/signup", json={"ticket": _ticket(client, "signup"), "login_id": login_id,
                                                 "password": pw, "confirm": pw})


def test_only_addresses_registered_by_a_supervisor_can_sign_up(client):  # noqa: F811
    r = client.post("/api/auth/otp", json={"email": EMAIL, "purpose": "signup"})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "email_not_registered"
    assert not accounts.OUTBOX  # nothing sent to an unknown address
    asha = {"Authorization": f"Bearer {login(client)}"}
    assert client.post("/api/asha-emails", headers=asha, json={"email": EMAIL, "full_name": "X Y"}).status_code == 403
    row = _register(client)
    assert row["email"] == NORM and row["registered"] is False
    assert client.post("/api/asha-emails", headers=_sup(client), json={"email": NORM.upper(), "full_name": "Dup"}).status_code == 409
    for bad in ("kavita", "kavita@", "@gmail.com", "kavita@gmail", "a b@gmail.com", "kavita..p@gmail.com"):
        r = client.post("/api/asha-emails", headers=_sup(client), json={"email": bad, "full_name": "Bad"})
        assert r.json()["detail"]["code"] == "email_invalid", bad


def test_signup_then_login_with_login_id_only(client):  # noqa: F811
    _register(client)
    r = _signup(client)
    assert r.status_code == 200 and r.json()["login_id"] == "kavita.p"
    sent = accounts.OUTBOX[0]
    assert sent["to"] == NORM and "one-time code" in sent["subject"] and "मिनट" in sent["text"] and "मिनिटे" in sent["text"]
    ok = client.post("/api/auth/login", json={"username": "kavita.p", "password": "Shivapur#2026"})
    assert ok.status_code == 200
    u = ok.json()["user"]
    assert u["role"] == "asha" and u["full_name"] == "Kavita Pawar" and u["profile"]["village"] == "Shivapur"
    assert client.post("/api/auth/login", json={"username": NORM, "password": "Shivapur#2026"}).status_code == 401
    rows = client.get("/api/asha-emails", headers=_sup(client)).json()
    assert rows[0]["registered"] and rows[0]["login_id"] == "kavita.p"
    # the same address cannot sign up twice, and a registered address cannot be removed from the list
    assert client.post("/api/auth/otp", json={"email": EMAIL, "purpose": "signup"}).json()["detail"]["code"] == "email_has_account"
    assert client.delete(f"/api/asha-emails/{rows[0]['id']}", headers=_sup(client)).status_code == 409


@pytest.mark.parametrize("pw,problem", [
    ("short1", "pw_short"),
    ("onlyletters", "pw_digit"),
    ("1234567890", "pw_letter"),
    ("password123", "pw_common"),
    ("kavita.p2026", "pw_personal"),  # contains the login ID
    ("XKavita.pawar9", "pw_personal"),  # contains the email name
])
def test_password_rules(client, pw, problem):  # noqa: F811
    _register(client)
    t = _ticket(client, "signup")
    r = client.post("/api/auth/signup", json={"ticket": t, "login_id": "kavita.p", "password": pw, "confirm": pw})
    assert r.status_code == 400 and r.json()["detail"]["code"] == "password_weak" and problem in r.json()["detail"]["problems"]


def test_confirmation_login_id_rules_and_single_use_ticket(client):  # noqa: F811
    _register(client)
    t = _ticket(client, "signup")
    bad = client.post("/api/auth/signup", json={"ticket": t, "login_id": "kavita.p", "password": "Shivapur#2026", "confirm": "Shivapur#2027"})
    assert bad.json()["detail"]["code"] == "password_mismatch"
    for lid, code in (("ka", "login_id_invalid"), ("Has Space", "login_id_invalid"), ("supervisor", "login_id_taken"),
                      ("asha", "login_id_taken")):
        r = client.post("/api/auth/signup", json={"ticket": t, "login_id": lid, "password": "Shivapur#2026", "confirm": "Shivapur#2026"})
        assert r.json()["detail"]["code"] == code, lid
    assert client.post("/api/auth/signup", json={"ticket": t, "login_id": "kavita.p", "password": "Shivapur#2026",
                                                 "confirm": "Shivapur#2026"}).status_code == 200
    again = client.post("/api/auth/signup", json={"ticket": t, "login_id": "kavita.q", "password": "Shivapur#2026", "confirm": "Shivapur#2026"})
    assert again.json()["detail"]["code"] == "ticket_invalid"  # single use


def test_otp_protections(client, monkeypatch):  # noqa: F811
    _register(client)
    client.post("/api/auth/otp", json={"email": EMAIL, "purpose": "signup"})
    code = _code()
    with get_db() as db:  # only an HMAC of the code is stored
        assert all(code not in o.code_hash for o in db.scalars(select(EmailOtp)))
    wrong = "000000" if code != "000000" else "111111"
    r = client.post("/api/auth/otp/verify", json={"email": EMAIL, "purpose": "signup", "code": wrong})
    assert r.json()["detail"] == {"code": "otp_wrong", "attempts_left": 4}
    for _ in range(4):
        client.post("/api/auth/otp/verify", json={"email": EMAIL, "purpose": "signup", "code": wrong})
    locked = client.post("/api/auth/otp/verify", json={"email": EMAIL, "purpose": "signup", "code": code})
    assert locked.json()["detail"]["code"] == "otp_locked"  # 5 wrong tries: even the right code no longer works
    client.post("/api/auth/otp", json={"email": EMAIL, "purpose": "signup"})
    code2 = _code()
    with get_db() as db:  # expired codes are refused
        o = db.scalars(select(EmailOtp).order_by(EmailOtp.id.desc())).first()
        o.expires_at = o.expires_at - timedelta(minutes=10)
        db.commit()
    assert client.post("/api/auth/otp/verify", json={"email": EMAIL, "purpose": "signup", "code": code2}).json()["detail"]["code"] == "otp_expired"
    monkeypatch.setattr(accounts, "OTP_RESEND_S", 45)
    wait = client.post("/api/auth/otp", json={"email": EMAIL, "purpose": "signup"})  # the last code was just sent
    assert wait.status_code == 429 and wait.json()["detail"]["code"] == "otp_wait" and wait.json()["detail"]["wait"] > 0
    monkeypatch.setattr(accounts, "OTP_RESEND_S", 0)
    for _ in range(3):  # codes 3, 4 and 5 of this hour
        assert client.post("/api/auth/otp", json={"email": EMAIL, "purpose": "signup"}).status_code == 200
    too_many = client.post("/api/auth/otp", json={"email": EMAIL, "purpose": "signup"})
    assert too_many.status_code == 429 and too_many.json()["detail"]["code"] == "otp_too_many"  # 5 per hour


def test_a_new_code_cancels_the_previous_one(client):  # noqa: F811
    _register(client)
    client.post("/api/auth/otp", json={"email": EMAIL, "purpose": "signup"})
    first = _code()
    client.post("/api/auth/otp", json={"email": EMAIL, "purpose": "signup"})
    r = client.post("/api/auth/otp/verify", json={"email": EMAIL, "purpose": "signup", "code": first})
    assert r.status_code == 400


def test_forgot_password_one_code_logs_out_other_devices_and_notifies(client, caplog):  # noqa: F811
    _register(client)
    _signup(client)
    old = client.post("/api/auth/login", json={"username": "kavita.p", "password": "Shivapur#2026"}).json()["token"]
    with caplog.at_level(logging.INFO, logger="JanVaani.accounts"):
        t = _ticket(client, "reset")
        r = client.post("/api/auth/password-reset", json={"ticket": t, "password": "Wadgaon@4455", "confirm": "Wadgaon@4455"})
    assert r.status_code == 200
    assert accounts.OUTBOX[-1]["subject"] == "JanVaani: your password was changed"  # a notice, not a second code
    assert all("kavita.pawar@" not in m.getMessage() for m in caplog.records)  # addresses are masked in logs
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {old}"}).status_code == 401  # other devices out
    assert client.post("/api/auth/login", json={"username": "kavita.p", "password": "Shivapur#2026"}).status_code == 401
    assert client.post("/api/auth/login", json={"username": "kavita.p", "password": "Wadgaon@4455"}).status_code == 200
    assert client.post("/api/auth/password-reset", json={"ticket": t, "password": "Other@99887", "confirm": "Other@99887"}).status_code == 400


def test_forgot_password_does_not_reveal_whether_an_address_has_an_account(client):  # noqa: F811
    unknown = client.post("/api/auth/otp", json={"email": "someone@example.org", "purpose": "reset"})
    _register(client)
    pending = client.post("/api/auth/otp", json={"email": EMAIL, "purpose": "reset"})  # registered, no account yet
    assert unknown.status_code == pending.status_code == 200
    assert set(unknown.json()) == set(pending.json()) == {"sent", "resend_after", "email"}
    assert not accounts.OUTBOX  # but nothing was actually sent


def test_mock_email_is_refused_in_production(client, monkeypatch):  # noqa: F811
    _register(client)
    monkeypatch.setenv("APP_ENV", "production")
    r = client.post("/api/auth/otp", json={"email": EMAIL, "purpose": "signup"})
    assert r.status_code == 503 and r.json()["detail"]["code"] == "email_unavailable" and not accounts.OUTBOX


def test_smtp_provider_sends_through_gmail_and_never_logs_secrets(client, monkeypatch, caplog):  # noqa: F811
    sent = {}

    class FakeSMTP:
        def __init__(self, host, port, context=None, timeout=None):
            sent["server"] = (host, port)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def login(self, user, password):
            sent["login"] = (user, password)

        def send_message(self, msg):
            sent["msg"] = msg

    monkeypatch.setenv("EMAIL_PROVIDER", "smtp")
    monkeypatch.setenv("SMTP_USER", "JanVaani.test@gmail.com")
    monkeypatch.setenv("SMTP_PASSWORD", "app-password-xyz")
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)
    _register(client)
    with caplog.at_level(logging.DEBUG):
        r = client.post("/api/auth/otp", json={"email": EMAIL, "purpose": "signup"})
    assert r.status_code == 200
    assert sent["server"] == ("smtp.gmail.com", 465) and sent["login"] == ("JanVaani.test@gmail.com", "app-password-xyz")
    assert sent["msg"]["To"] == NORM and sent["msg"]["From"] == "JanVaani <JanVaani.test@gmail.com>"
    code = re.search(r"\d{6}", sent["msg"]["Subject"]).group(0)
    logs = " ".join(m.getMessage() for m in caplog.records)
    assert "app-password-xyz" not in logs and code not in logs and NORM not in logs


def test_failed_send_keeps_the_previous_code_and_says_so(client, monkeypatch):  # noqa: F811
    _register(client)
    client.post("/api/auth/otp", json={"email": EMAIL, "purpose": "signup"})
    first = _code()

    def boom(*a, **k):
        raise smtplib.SMTPAuthenticationError(535, b"bad credentials")

    monkeypatch.setenv("EMAIL_PROVIDER", "smtp")
    monkeypatch.setenv("SMTP_USER", "x@gmail.com")
    monkeypatch.setenv("SMTP_PASSWORD", "y")
    monkeypatch.setattr(smtplib, "SMTP_SSL", boom)
    r = client.post("/api/auth/otp", json={"email": EMAIL, "purpose": "signup"})
    assert r.status_code == 503 and r.json()["detail"]["code"] == "email_unavailable"
    monkeypatch.setenv("EMAIL_PROVIDER", "mock")
    assert client.post("/api/auth/otp/verify", json={"email": EMAIL, "purpose": "signup", "code": first}).status_code == 200


def test_login_lockout_after_repeated_wrong_passwords(client):  # noqa: F811
    for _ in range(5):
        assert client.post("/api/auth/login", json={"username": "asha", "password": "wrong"}).status_code == 401
    r = client.post("/api/auth/login", json={"username": "asha", "password": "asha123"})
    assert r.status_code == 429 and r.json()["detail"]["code"] == "login_locked"


def test_password_hashing_upgrade_keeps_old_passwords_working():
    import hashlib
    legacy = "abcd$" + hashlib.pbkdf2_hmac("sha256", b"asha123", b"abcd", 100_000).hex()
    assert verify_password("asha123", legacy) and not verify_password("wrong", legacy)
    new = hash_password("Shivapur#2026")
    assert new.startswith("pbkdf2$") and verify_password("Shivapur#2026", new)
    with get_db() as db:
        assert db.scalar(select(User).where(User.username == "asha")).password_hash.startswith("pbkdf2$")
