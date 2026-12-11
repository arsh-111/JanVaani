"""Sign in with Google: only supervisor-registered ASHA addresses, never supervisors, state / nonce / PKCE checked,
the JanVaani token only through a single-use code.
Google itself is mocked (its token endpoint)."""
import base64
import hashlib
import json
import time
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from app import google_auth
from app.db import AuditLog, User, get_db

from .test_accounts import _register, _sup, fresh  # noqa: F401  (fixture re-use)
from .test_integration import client, login  # noqa: F401

@pytest.fixture(autouse=True)
def google(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "test-secret")
    google_auth._codes.clear()
    seen = {}

    def token_endpoint(url, data, timeout):  # what Google returns for a code
        seen.update(data)
        claims = {"iss": "https://accounts.google.com", "aud": "cid.apps.googleusercontent.com", "sub": seen.get("_sub", "g-1"),
                  "email": seen.get("_email", "kavita.pawar@gmail.com"), "email_verified": seen.get("_verified", True),
                  "nonce": seen.get("_nonce"), "exp": int(time.time()) + 300, "name": "Kavita"}
        body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
        return httpx.Response(200, json={"id_token": f"e30.{body}.sig", "access_token": "x"})

    monkeypatch.setattr(google_auth.httpx, "post", token_endpoint)
    return seen


def _start(client):  # noqa: F811
    r = client.get("/api/auth/google/start", headers={"host": "localhost:8080"}, follow_redirects=False)
    return r, parse_qs(urlparse(r.headers["location"]).query)


def _sign_in(client, google, **who):  # noqa: F811
    """Full round trip -> the fragment Google's callback sends back, as a dict."""
    r, q = _start(client)
    assert r.status_code == 302, r.text
    google.update({"_nonce": q["nonce"][0], **{f"_{k}": v for k, v in who.items()}})
    back = client.get(f"/api/auth/google/callback?code=abc&state={q['state'][0]}", follow_redirects=False)
    assert back.status_code == 302
    loc = back.headers["location"]
    return loc, {k: v[0] for k, v in parse_qs(urlparse(loc).fragment).items()}


def test_start_uses_pkce_state_nonce_and_minimal_scopes(client, google):  # noqa: F811
    r, q = _start(client)
    assert r.headers["location"].startswith(google_auth.AUTH_URL)
    assert q["scope"] == ["openid email profile"] and q["code_challenge_method"] == ["S256"] and q["state"] and q["nonce"]
    assert q["redirect_uri"] == ["http://localhost:8080/api/auth/google/callback"]  # the address that was opened
    cookie = r.headers["set-cookie"]
    assert "httponly" in cookie.lower() and "samesite=lax" in cookie.lower() and "Path=/api/auth/google" in cookie
    assert "test-secret" not in r.headers["location"]


def test_verifier_matches_challenge(client, google):  # noqa: F811
    _register(client)
    r, q = _start(client)
    google["_nonce"] = q["nonce"][0]
    client.get(f"/api/auth/google/callback?code=abc&state={q['state'][0]}", follow_redirects=False)
    assert base64.urlsafe_b64encode(hashlib.sha256(google["code_verifier"].encode()).digest()).decode().rstrip("=") \
        == q["code_challenge"][0]


def test_registered_asha_gets_an_account_and_a_single_use_code(client, google):  # noqa: F811
    _register(client)
    loc, frag = _sign_in(client, google)
    assert loc.startswith("/#") and "google_code" in frag
    r = client.post("/api/auth/google/exchange", json={"code": frag["google_code"]})
    assert r.status_code == 200
    user = r.json()["user"]
    assert user["role"] == "asha" and user["full_name"] == "Kavita Pawar" and user["profile"]["village"] == "Shivapur"
    assert "google_sub" not in user["profile"]
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {r.json()['token']}"}).status_code == 200
    # single use
    assert client.post("/api/auth/google/exchange", json={"code": frag["google_code"]}).status_code == 401
    # the supervisor sees she signed in with Google
    row = client.get("/api/asha-emails", headers=_sup(client)).json()[0]
    assert row["registered"] and row["google"] and row["login_id"] == "kavita.pawar"
    # second sign-in: same account, no new one
    _, frag2 = _sign_in(client, google)
    assert client.post("/api/auth/google/exchange", json={"code": frag2["google_code"]}).json()["user"]["id"] == user["id"]
    with get_db() as db:
        assert db.query(User).filter(User.role == "asha").count() == 2  # demo asha + Kavita


def test_unregistered_or_unverified_addresses_are_refused(client, google):  # noqa: F811
    _, frag = _sign_in(client, google)
    assert frag == {"google_error": "google_not_registered"}
    _register(client)
    _, frag = _sign_in(client, google, verified=False)
    assert frag == {"google_error": "google_not_registered"}
    with get_db() as db:
        rows = db.query(AuditLog).filter(AuditLog.action == "google_login_denied").all()
    assert rows and all("kavita.pawar@gmail.com" not in json.dumps(r.detail) for r in rows)


def test_supervisor_can_never_sign_in_with_google(client, google):  # noqa: F811
    from app.db import AshaEmail

    _register(client)
    with get_db() as db:  # even if a supervisor's account were linked to a registered address
        sup = db.query(User).filter(User.role == "supervisor").one()
        db.query(AshaEmail).one().user_id = sup.id
        db.commit()
    _, frag = _sign_in(client, google)
    assert frag == {"google_error": "google_not_registered"}


def test_account_stays_bound_to_the_first_google_account(client, google):  # noqa: F811
    _register(client)
    _, frag = _sign_in(client, google, sub="g-1")
    assert "google_code" in frag
    _, frag = _sign_in(client, google, sub="g-other")
    assert frag == {"google_error": "google_not_registered"}


def test_bad_state_nonce_or_missing_cookie_fail_safely(client, google):  # noqa: F811
    _register(client)
    _, q = _start(client)
    google["_nonce"] = q["nonce"][0]
    r = client.get("/api/auth/google/callback?code=abc&state=forged", follow_redirects=False)
    assert "google_error=google_expired" in r.headers["location"]
    _, q = _start(client)
    google["_nonce"] = "someone-elses-nonce"
    r = client.get(f"/api/auth/google/callback?code=abc&state={q['state'][0]}", follow_redirects=False)
    assert "google_error=google_failed" in r.headers["location"]
    client.cookies.clear()
    r = client.get("/api/auth/google/callback?code=abc&state=x", follow_redirects=False)
    assert r.headers["location"] == "/#google_error=google_expired"
    _, q = _start(client)
    r = client.get(f"/api/auth/google/callback?error=access_denied&state={q['state'][0]}", follow_redirects=False)
    assert "google_error=google_cancelled" in r.headers["location"]


def test_expired_code_is_refused(client, google, monkeypatch):  # noqa: F811
    _register(client)
    _, frag = _sign_in(client, google)
    real = time.time
    monkeypatch.setattr(google_auth.time, "time", lambda: real() + 61)
    assert client.post("/api/auth/google/exchange", json={"code": frag["google_code"]}).status_code == 401


def test_disabled_without_keys(client, monkeypatch):  # noqa: F811
    monkeypatch.delenv("GOOGLE_CLIENT_SECRET")
    assert client.get("/api/auth/providers").json() == {"google": False}
    r = client.get("/api/auth/google/start", follow_redirects=False)
    assert r.headers["location"] == "/#google_error=google_disabled"


def test_google_returns_to_the_address_that_was_opened(client, google, monkeypatch):  # noqa: F811
    """No GOOGLE_REDIRECT_URI: a phone on the hosted site must come back to the hosted site, never to localhost."""
    _register(client)
    hosted = "frontend-production-25a39ee5.up.railway.app"
    r = client.get(f"https://{hosted}/api/auth/google/start", follow_redirects=False)
    q = parse_qs(urlparse(r.headers["location"]).query)
    assert q["redirect_uri"] == [f"https://{hosted}/api/auth/google/callback"]
    assert "secure" in r.headers["set-cookie"].lower()
    google["_nonce"] = q["nonce"][0]
    back = client.get(f"https://{hosted}/api/auth/google/callback?code=abc&state={q['state'][0]}", follow_redirects=False)
    assert google["redirect_uri"] == f"https://{hosted}/api/auth/google/callback"  # same URI at the code exchange
    assert "google_code=" in back.headers["location"]
    r = client.get("/api/auth/google/start", headers={"host": "localhost:8080"}, follow_redirects=False)
    assert parse_qs(urlparse(r.headers["location"]).query)["redirect_uri"] == ["http://localhost:8080/api/auth/google/callback"]
    monkeypatch.setenv("GOOGLE_REDIRECT_URI", "https://janvaani.example/api/auth/google/callback")
    r = client.get(f"https://{hosted}/api/auth/google/start", follow_redirects=False)
    assert parse_qs(urlparse(r.headers["location"]).query)["redirect_uri"] == ["https://janvaani.example/api/auth/google/callback"]
