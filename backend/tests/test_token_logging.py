"""The login token never lands in server logs: the browser authenticates the interview WebSocket with a first
message (not the URL), and query strings are stripped from uvicorn's access / WebSocket log lines."""
import json
import logging

import pytest
from starlette.websockets import WebSocketDisconnect

from app.main import _RedactQueryStrings

from .test_integration import client, login, read_until  # noqa: F401  (fixture re-use)


def _session(client):  # noqa: F811
    token = login(client)
    rid = client.post("/api/sessions", json={"lang": "mr"}, headers={"Authorization": f"Bearer {token}"}).json()["record_id"]
    return token, rid


def test_websocket_authenticates_with_a_first_message(client):  # noqa: F811
    token, rid = _session(client)
    seen: list[dict] = []
    with client.websocket_connect(f"/ws/session/{rid}?lang=mr&conv=auto&mode=manual") as ws:
        ws.send_text(json.dumps({"type": "auth", "token": token}))
        assert read_until(ws, {"session"}, seen)["record_id"] == rid
        read_until(ws, {"awaiting"}, seen)


@pytest.mark.parametrize("first", [json.dumps({"type": "auth", "token": "forged.token"}),
                                   json.dumps({"type": "utterance", "text": "hi"})])
def test_websocket_without_a_valid_auth_message_is_refused(client, first):  # noqa: F811
    _, rid = _session(client)
    with client.websocket_connect(f"/ws/session/{rid}?lang=mr") as ws:
        ws.send_text(first)
        assert ws.receive_json() == {"type": "error", "message": "Not logged in"}
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_json()
        assert e.value.code == 4401


def _record(msg, args):
    return logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, msg, args, None)


def test_access_log_lines_lose_their_query_strings():
    f = _RedactQueryStrings()
    # uvicorn.access: '%s - "%s %s HTTP/%s" %d' with (client, method, path?query, version, status)
    r = _record('%s - "%s %s HTTP/%s" %d', ("10.0.0.1:5", "GET", "/api/records/abc/pdf?token=SECRET&lang=mr", "1.1", 200))
    assert f.filter(r) and "SECRET" not in r.getMessage() and "/api/records/abc/pdf?<redacted>" in r.getMessage()
    assert r.args[4] == 200  # the access formatter still gets its 5 arguments
    # uvicorn.error WebSocket line: '%s - "WebSocket %s" [accepted]'
    r = _record('%s - "WebSocket %s" [accepted]', ("10.0.0.1:5", "/ws/session/abc?token=SECRET&lang=mr"))
    f.filter(r)
    assert "SECRET" not in r.getMessage() and "/ws/session/abc?<redacted>" in r.getMessage()
    r = _record('%s - "%s %s HTTP/%s" %d', ("10.0.0.1:5", "GET", "/api/tts?text=सुनीता&lang=mr", "1.1", 200))
    f.filter(r)
    assert "सुनीता" not in r.getMessage()
    r = _record("Application startup complete.", ())
    assert f.filter(r) and r.getMessage() == "Application startup complete."
