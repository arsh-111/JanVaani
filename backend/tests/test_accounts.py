"""Mobile sign-up / forgotten password: only supervisor-registered numbers, one OTP per flow, password rules,
login by login ID only, and the conventional protections (expiry, attempts, resend wait, single use, lockout)."""
import logging
from datetime import timedelta

import pytest
from sqlalchemy import select

from app import accounts
from app.db import OtpCode, User, get_db, hash_password, verify_password

from .test_integration import client, login  # noqa: F401  (fixture re-use)

PHONE = "98765 43210"
E164 = "+919876543210"


@pytest.fixture(autouse=True)
def dev_otp(monkeypatch):
    monkeypatch.setenv("OTP_DEV_ECHO", "true")  # the code comes back in the response (development only)
    monkeypatch.setattr(accounts, "OTP_RESEND_S", 0)
    from app import main

    main._login_fails.clear()
    main._otp_ip.clear()


def _sup(client):  # noqa: F811
    return {"Authorization": f"Bearer {login(client, 'supervisor', 'super123')}"}


def _register(client, phone=PHONE, name="Kavita Pawar"):  # noqa: F811
    r = client.post("/api/asha-phones", headers=_sup(client), json={"phone": phone, "full_name": name, "village": "Shivapur"})
    assert r.status_code == 201, r.text
    return r.json()


def _ticket(client, purpose, phone=PHONE):  # noqa: F811
    code = client.post("/api/auth/otp", json={"phone": phone, "purpose": purpose}).json()["dev_code"]
    return client.post("/api/auth/otp/verify", json={"phone": phone, "purpose": purpose, "code": code}).json()["ticket"]


def _signup(client, login_id="kavita.p", pw="Shivapur#2026"):  # noqa: F811
    return client.post("/api/auth/signup", json={"ticket": _ticket(client, "signup"), "login_id": login_id,
                                                 "password": pw, "confirm": pw})


def test_only_numbers_registered_by_a_supervisor_can_sign_up(client):  # noqa: F811
    r = client.post("/api/auth/otp", json={"phone": PHONE, "purpose": "signup"})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "phone_not_registered"
    asha = {"Authorization": f"Bearer {login(client)}"}
    assert client.post("/api/asha-phones", headers=asha, json={"phone": PHONE, "full_name": "X Y"}).status_code == 403
    row = _register(client)
    assert row["phone"] == E164 and row["registered"] is False
    assert client.post("/api/asha-phones", headers=_sup(client), json={"phone": "+91 98765-43210", "full_name": "Dup"}).status_code == 409
    assert client.post("/api/asha-phones", headers=_sup(client), json={"phone": "12345", "full_name": "Bad"}).json()["detail"]["code"] == "phone_invalid"


def test_signup_then_login_with_login_id_only(client):  # noqa: F811
    _register(client)
    r = _signup(client)
    assert r.status_code == 200 and r.json()["login_id"] == "kavita.p"
    ok = client.post("/api/auth/login", json={"username": "kavita.p", "password": "Shivapur#2026"})
    assert ok.status_code == 200
    u = ok.json()["user"]
    assert u["role"] == "asha" and u["full_name"] == "Kavita Pawar" and u["profile"]["village"] == "Shivapur"
    assert client.post("/api/auth/login", json={"username": E164, "password": "Shivapur#2026"}).status_code == 401
    rows = client.get("/api/asha-phones", headers=_sup(client)).json()
    assert rows[0]["registered"] and rows[0]["login_id"] == "kavita.p"
    # the same number cannot sign up twice, and a registered number cannot be removed from the list
    assert client.post("/api/auth/otp", json={"phone": PHONE, "purpose": "signup"}).json()["detail"]["code"] == "phone_has_account"
    assert client.delete(f"/api/asha-phones/{rows[0]['id']}", headers=_sup(client)).status_code == 409


@pytest.mark.parametrize("pw,confirm,problem", [
    ("short1", "short1", "pw_short"),
    ("onlyletters", "onlyletters", "pw_digit"),
    ("1234567890", "1234567890", "pw_letter"),
    ("password123", "password123", "pw_common"),
    ("kavita.p2026", "kavita.p2026", "pw_personal"),  # contains the login ID
    ("Pass543210x", "Pass543210x", "pw_personal"),  # contains the phone number's last digits
])
def test_password_rules(client, pw, confirm, problem):  # noqa: F811
    _register(client)
    t = _ticket(client, "signup")
    r = client.post("/api/auth/signup", json={"ticket": t, "login_id": "kavita.p", "password": pw, "confirm": confirm})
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
    code = client.post("/api/auth/otp", json={"phone": PHONE, "purpose": "signup"}).json()["dev_code"]
    with get_db() as db:  # only an HMAC of the code is stored
        assert all(code not in o.code_hash for o in db.scalars(select(OtpCode)))
    wrong = "000000" if code != "000000" else "111111"
    r = client.post("/api/auth/otp/verify", json={"phone": PHONE, "purpose": "signup", "code": wrong})
    assert r.json()["detail"] == {"code": "otp_wrong", "attempts_left": 4}
    for _ in range(4):
        client.post("/api/auth/otp/verify", json={"phone": PHONE, "purpose": "signup", "code": wrong})
    locked = client.post("/api/auth/otp/verify", json={"phone": PHONE, "purpose": "signup", "code": code})
    assert locked.json()["detail"]["code"] == "otp_locked"  # 5 wrong tries: even the right code no longer works
    code2 = client.post("/api/auth/otp", json={"phone": PHONE, "purpose": "signup"}).json()["dev_code"]
    with get_db() as db:  # expired codes are refused
        o = db.scalars(select(OtpCode).order_by(OtpCode.id.desc())).first()
        o.expires_at = o.expires_at - timedelta(minutes=10)
        db.commit()
    assert client.post("/api/auth/otp/verify", json={"phone": PHONE, "purpose": "signup", "code": code2}).json()["detail"]["code"] == "otp_expired"
    monkeypatch.setattr(accounts, "OTP_RESEND_S", 45)
    wait = client.post("/api/auth/otp", json={"phone": PHONE, "purpose": "signup"})  # the last code was just sent
    assert wait.status_code == 429 and wait.json()["detail"]["code"] == "otp_wait" and wait.json()["detail"]["wait"] > 0
    monkeypatch.setattr(accounts, "OTP_RESEND_S", 0)
    for _ in range(3):  # codes 3, 4 and 5 of this hour
        assert client.post("/api/auth/otp", json={"phone": PHONE, "purpose": "signup"}).status_code == 200
    too_many = client.post("/api/auth/otp", json={"phone": PHONE, "purpose": "signup"})
    assert too_many.status_code == 429 and too_many.json()["detail"]["code"] == "otp_too_many"  # 5 per hour


def test_a_new_code_cancels_the_previous_one(client):  # noqa: F811
    _register(client)
    first = client.post("/api/auth/otp", json={"phone": PHONE, "purpose": "signup"}).json()["dev_code"]
    client.post("/api/auth/otp", json={"phone": PHONE, "purpose": "signup"})
    r = client.post("/api/auth/otp/verify", json={"phone": PHONE, "purpose": "signup", "code": first})
    assert r.status_code == 400


def test_forgot_password_one_otp_logs_out_other_devices_and_notifies(client, caplog):  # noqa: F811
    _register(client)
    _signup(client)
    old = client.post("/api/auth/login", json={"username": "kavita.p", "password": "Shivapur#2026"}).json()["token"]
    with caplog.at_level(logging.WARNING, logger="janwani.accounts"):
        t = _ticket(client, "reset")
        r = client.post("/api/auth/password-reset", json={"ticket": t, "password": "Wadgaon@4455", "confirm": "Wadgaon@4455"})
    assert r.status_code == 200
    assert any("password was changed" in m.getMessage() for m in caplog.records)  # notification SMS, no second OTP
    assert all("9876543210" not in m.getMessage() for m in caplog.records)  # numbers are masked in logs
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {old}"}).status_code == 401  # other devices out
    assert client.post("/api/auth/login", json={"username": "kavita.p", "password": "Shivapur#2026"}).status_code == 401
    assert client.post("/api/auth/login", json={"username": "kavita.p", "password": "Wadgaon@4455"}).status_code == 200
    assert client.post("/api/auth/password-reset", json={"ticket": t, "password": "Other@99887", "confirm": "Other@99887"}).status_code == 400


def test_forgot_password_does_not_reveal_whether_a_number_has_an_account(client, monkeypatch):  # noqa: F811
    monkeypatch.delenv("OTP_DEV_ECHO")
    unknown = client.post("/api/auth/otp", json={"phone": "9123456780", "purpose": "reset"})
    _register(client)
    pending = client.post("/api/auth/otp", json={"phone": PHONE, "purpose": "reset"})  # registered, no account yet
    assert unknown.status_code == pending.status_code == 200
    assert set(unknown.json()) == set(pending.json()) == {"sent", "resend_after", "phone"}


def test_mock_sms_is_refused_in_production(client, monkeypatch):  # noqa: F811
    _register(client)
    monkeypatch.setenv("APP_ENV", "production")
    r = client.post("/api/auth/otp", json={"phone": PHONE, "purpose": "signup"})
    assert r.status_code == 503 and r.json()["detail"]["code"] == "sms_unavailable" and "dev_code" not in r.text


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
