"""Production hardening: database settings and indexes, upload size caps, and live-session bookkeeping."""
import json
import time

from sqlalchemy import text

from app import bodylimit, main
from app.db import get_db

from .test_integration import client, login, read_until  # noqa: F401  (fixture re-use)


def _hdr(t):
    return {"Authorization": f"Bearer {t}"}


def _eventually(check, seconds=5.0):
    """The server ends a connection on its own event loop, a moment after the test client closed it."""
    deadline = time.time() + seconds
    while not check() and time.time() < deadline:
        time.sleep(0.02)
    return check()


def test_sqlite_runs_in_wal_mode_with_the_list_indexes(client):  # noqa: F811
    with get_db() as db:
        assert db.execute(text("PRAGMA journal_mode")).scalar() == "wal"
        assert db.execute(text("PRAGMA busy_timeout")).scalar() >= 5000
        names = set(db.execute(text("SELECT name FROM sqlite_master WHERE type = 'index'")).scalars())
    assert {"ix_records_owner_created", "ix_records_created", "ix_records_status_submitted", "ix_audit_action_id"} <= names


def test_offline_audio_upload_is_capped_and_stored_in_parts(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(bodylimit, "AUDIO_MAX_BYTES", 1000)
    asha = login(client)
    rid = client.post("/api/sessions", json={"lang": "mr"}, headers=_hdr(asha)).json()["record_id"]
    url = f"/api/records/{rid}/audio"
    r = client.post(url, content=b"\0" * 1001, headers=_hdr(asha))
    assert r.status_code == 413 and r.json()["detail"]["code"] == "too_large"
    assert client.post(url, content=b"", headers=_hdr(asha)).status_code == 400
    assert client.post(url, content=b"\0" * 1000, headers=_hdr(asha)).json() == {"stored": 1000}
    assert client.post(url, content=b"\1" * 10, headers=_hdr(asha)).json() == {"stored": 10}
    assert len(list(main.AUDIO_DIR.glob(f"{rid}-*.pcm"))) == 2  # two parts, two files: none overwritten


def test_an_oversized_declared_body_is_refused_before_it_is_read(client):  # noqa: F811
    sup = login(client, "supervisor", "super123")
    r = client.post("/api/forms", content=b"%PDF", headers={**_hdr(sup), "Content-Length": str(bodylimit.PDF_MAX_BYTES + 1)})
    assert r.status_code == 413


def test_a_closed_interview_leaves_no_session_in_memory(client):  # noqa: F811
    asha = login(client)
    rid = client.post("/api/sessions", json={"lang": "mr"}, headers=_hdr(asha)).json()["record_id"]
    seen: list[dict] = []
    with client.websocket_connect(f"/ws/session/{rid}?token={asha}&lang=mr&conv=auto&mode=auto") as ws:
        read_until(ws, {"question"}, seen)
        assert rid in main.SESSIONS and main.LIVE.get(rid) == 1
        ws.send_text(json.dumps({"type": "utterance", "text": "माझं नाव सुनीता पाटील आहे"}))
        read_until(ws, {"answer_extracted"}, seen)
    assert _eventually(lambda: rid not in main.SESSIONS and rid not in main.LIVE)
    # the answer was saved when the connection ended
    assert client.get(f"/api/records/{rid}", headers=_hdr(asha)).json()["answers"].get("name")


def test_a_reconnect_keeps_the_newer_session(client):  # noqa: F811
    asha = login(client)
    rid = client.post("/api/sessions", json={"lang": "mr"}, headers=_hdr(asha)).json()["record_id"]
    url = f"/ws/session/{rid}?token={asha}&lang=mr&conv=auto&mode=manual"
    with client.websocket_connect(url) as old:
        read_until(old, {"awaiting"}, [])
        with client.websocket_connect(url) as new:
            read_until(new, {"awaiting"}, [])
            newer = main.SESSIONS[rid]
            assert main.LIVE[rid] == 2
            old.close()
            assert _eventually(lambda: main.LIVE.get(rid) == 1)
            new.send_text(json.dumps({"type": "ping"}))
            read_until(new, {"pong"}, [])
            assert main.SESSIONS.get(rid) is newer and main.LIVE[rid] == 1  # the old one's ending did not drop it
    assert _eventually(lambda: rid not in main.SESSIONS and rid not in main.LIVE)
