"""Field readiness: the filled form as page images (phones without an inline PDF viewer), and the speech-service
status the supervisor sees (e.g. Sarvam out of credits)."""
import json

import pytest

from app import providers, speechstatus
from app.providers import sarvam

from .test_integration import client, login, read_until  # noqa: F401  (fixture re-use)
from .test_stt_dropout import DroppingSarvamWS


def _record(client):  # noqa: F811
    token = login(client)
    rid = client.post("/api/sessions", json={"lang": "mr"}, headers={"Authorization": f"Bearer {token}"}).json()["record_id"]
    return token, rid


def test_form_pages_as_images(client):  # noqa: F811
    token, rid = _record(client)
    pages = client.get(f"/api/records/{rid}/pages?token={token}").json()["pages"]
    assert pages == [2, 3]  # the two form pages of the official CBAC (not the covering letter)
    r = client.get(f"/api/records/{rid}/pages/2.png?token={token}")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and r.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert r.headers["cache-control"] == "private, no-store"
    assert client.get(f"/api/records/{rid}/pages/0.png?token={token}").status_code == 404  # covering letter
    assert client.get(f"/api/records/{rid}/pages/2.png").status_code == 401  # same login rules as the PDF


@pytest.mark.parametrize("message,state", [
    ("received 1003 (unsupported data) Credits exhausted. Visit the API Dashboard", "out_of_credits"),
    ("429 {\"error\": {\"code\": \"insufficient_quota_error\"}}", "out_of_credits"),
    ("403 {\"error\": {\"code\": \"invalid_api_key_error\"}}", "key_rejected"),
    ("Connection reset by peer", "unavailable"),
])
def test_failures_are_classified(message, state):
    speechstatus.reset()
    speechstatus.failed("stt", message)
    assert speechstatus.snapshot({"stt": True})["stt"]["state"] == state
    speechstatus.ok("stt")
    assert speechstatus.snapshot({"stt": True})["stt"]["state"] == "ok"


def test_supervisor_sees_out_of_credits_after_an_interview_hits_it(client, monkeypatch):  # noqa: F811
    import websockets

    speechstatus.reset()

    async def connect(*a, **k):
        ws = DroppingSarvamWS(ok=0)
        orig = ws.send

        async def send(raw):
            try:
                await orig(raw)
            except ConnectionError:
                raise ConnectionError("received 1003 (unsupported data) Credits exhausted")
        ws.send = send
        return ws

    monkeypatch.setattr(websockets, "connect", connect)
    monkeypatch.setattr(providers, "stt_status", lambda: {"requested": "sarvam", "active": "sarvam", "warning": None})
    monkeypatch.setattr(providers, "make_stt", lambda active=None: sarvam.SarvamSTT("k"))
    token, rid = _record(client)
    sup = login(client, "supervisor", "super123")
    assert client.get("/api/status/speech", headers={"Authorization": f"Bearer {token}"}).status_code == 403
    assert client.get("/api/status/speech", headers={"Authorization": f"Bearer {sup}"}).json()["stt"]["state"] == "not_used_yet"
    seen: list[dict] = []
    with client.websocket_connect(f"/ws/session/{rid}?token={token}&lang=mr&conv=auto&mode=manual") as ws:
        read_until(ws, {"awaiting"}, seen)
        ws.send_bytes(b"\0" * 3200)
        read_until(ws, {"stt_error"}, seen)
    st = client.get("/api/status/speech", headers={"Authorization": f"Bearer {sup}"}).json()
    assert st["stt"]["state"] == "out_of_credits" and st["stt"]["since"]
    assert st["tts"]["state"] == "not_configured"
    assert json.dumps(st).count("Credits") == 0  # a state, not the provider's message
