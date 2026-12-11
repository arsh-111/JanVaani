"""Supervisor Activity: only sign-ins, with the person's name, role, method (Google / password) and a UTC time."""
from datetime import datetime

from app.db import AuditLog, User, audit, get_db

from .test_integration import client, login  # noqa: F401  (fixture re-use)


def test_lists_only_sign_ins_with_name_method_and_time(client):  # noqa: F811
    login(client)  # asha, password
    sup = {"Authorization": f"Bearer {login(client, 'supervisor', 'super123')}"}
    with get_db() as db:
        asha = db.query(User).filter(User.username == "asha").one()
        audit(db, "google_login", asha.id)
        audit(db, "session_start", asha.id, record_id="r1")  # not a sign-in
        audit(db, "login_failed", None, username="asha")      # not a successful sign-in
    rows = client.get("/api/audit/logins", headers=sup).json()
    assert [(r["login_id"], r["method"]) for r in rows[:3]] == [("asha", "google"), ("supervisor", "password"), ("asha", "password")]
    assert {r["role"] for r in rows} == {"asha", "supervisor"}
    assert rows[0]["name"] == asha.full_name
    assert datetime.fromisoformat(rows[0]["at"]).utcoffset() is not None  # zone included: shown in local time
    with get_db() as db:
        assert db.query(AuditLog).filter(AuditLog.action == "session_start").count() >= 1  # nothing deleted


def test_only_supervisors_see_it(client):  # noqa: F811
    asha = {"Authorization": f"Bearer {login(client)}"}
    assert client.get("/api/audit/logins", headers=asha).status_code == 403
    assert client.get("/api/audit/logins").status_code == 401
