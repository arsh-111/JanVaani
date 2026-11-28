"""Resume after Stop -> "Review now": the interview continues where it stopped. Only the questions Stop parked go
back to unanswered; answers corrected in the review screen are kept; submitted records cannot be resumed."""
import json

from .test_integration import client, login, read_until  # noqa: F401  (fixture re-use)


def _start(client):  # noqa: F811
    token = login(client)
    rid = client.post("/api/sessions", json={"lang": "en"}, headers={"Authorization": f"Bearer {token}"}).json()["record_id"]
    return token, rid


def _record(rid):
    from app.db import Record, get_db
    with get_db() as db:
        rec = db.get(Record, rid)
        return {"status": rec.status, "meta": dict(rec.field_meta or {}), "flags": list(rec.flags or []),
                "phase": (rec.state or {}).get("phase"), "answers": dict(rec.answers or {})}


def _stop(ws, seen):
    ws.send_text(json.dumps({"type": "finish", "force": True}))
    return read_until(ws, {"done"}, seen)


def test_resume_on_the_open_connection_continues_with_the_parked_questions(client):  # noqa: F811
    token, rid = _start(client)
    seen: list[dict] = []
    with client.websocket_connect(f"/ws/session/{rid}?token={token}&lang=en&conv=en&mode=auto") as ws:
        first = read_until(ws, {"question"}, seen)
        done = _stop(ws, seen)
        assert done["field_meta"][first["field_id"]]["status"] == "needs_review"
        parked = _record(rid)
        assert parked["status"] == "review" and "needs_review" in parked["flags"]

        ws.send_text(json.dumps({"type": "resume"}))
        read_until(ws, {"resumed"}, seen)
        q = read_until(ws, {"question", "done"}, seen)
    assert q["type"] == "question" and q["field_id"] == first["field_id"]  # back at the question where it stopped
    after = _record(rid)
    assert after["status"] == "in_progress" and after["phase"] == "asking"
    assert "needs_review" not in after["flags"]
    assert all(m["status"] not in ("needs_review",) and "stopped" not in m for m in after["meta"].values())
    assert after["meta"][first["field_id"]]["status"] == "pending"
    audit = client.get("/api/audit", headers={"Authorization": f"Bearer {login(client, 'supervisor', 'super123')}"}).json()
    assert any(a["action"] == "interview_resumed" and a["record_id"] == rid for a in audit)


def test_review_screen_corrections_survive_resume(client):  # noqa: F811
    token, rid = _start(client)
    seen: list[dict] = []
    with client.websocket_connect(f"/ws/session/{rid}?token={token}&lang=en&conv=en&mode=manual") as ws:
        read_until(ws, {"awaiting"}, seen)
        _stop(ws, seen)
        # the ASHA fills the name in the review screen (Modify -> Save), then resumes
        r = client.patch(f"/api/records/{rid}", json={"answers": {"name": "Kavita Pawar"}, "lang": "en"},
                         headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 200, r.text
        ws.send_text(json.dumps({"type": "resume"}))
        read_until(ws, {"resumed"}, seen)
        ev = read_until(ws, {"awaiting", "question", "done"}, seen)
    assert ev["type"] == "awaiting"  # Listen mode: waiting for the ASHA's next question
    after = _record(rid)
    assert after["answers"]["name"] == "Kavita Pawar"
    assert after["meta"]["name"]["status"] == "edited"  # not reset to unanswered
    assert after["meta"]["age"]["status"] == "pending"  # still unanswered: asked again


def test_reconnecting_with_resume_continues_instead_of_reopening_the_review(client):  # noqa: F811
    token, rid = _start(client)
    seen: list[dict] = []
    with client.websocket_connect(f"/ws/session/{rid}?token={token}&lang=en&conv=en&mode=auto") as ws:
        read_until(ws, {"question"}, seen)
        _stop(ws, seen)
    seen = []
    with client.websocket_connect(f"/ws/session/{rid}?token={token}&lang=en&conv=en&mode=auto&resume=1") as ws:
        read_until(ws, {"resumed"}, seen)
        ev = read_until(ws, {"question", "done"}, seen)
    assert ev["type"] == "question"
    assert _record(rid)["status"] == "in_progress"
    # without resume=1 a stopped interview still opens the review, as before
    with client.websocket_connect(f"/ws/session/{rid}?token={token}&lang=en&conv=en&mode=auto") as ws:
        ws.send_text(json.dumps({"type": "finish", "force": True}))
        assert read_until(ws, {"done"}, [])["type"] == "done"
    seen = []
    with client.websocket_connect(f"/ws/session/{rid}?token={token}&lang=en&conv=en&mode=auto") as ws:
        assert read_until(ws, {"done", "question"}, seen)["type"] == "done"


def test_nothing_to_resume_is_reported_and_changes_nothing(client):  # noqa: F811
    token, rid = _start(client)
    seen: list[dict] = []
    with client.websocket_connect(f"/ws/session/{rid}?token={token}&lang=en&conv=en&mode=auto") as ws:
        q = read_until(ws, {"question"}, seen)
        ws.send_text(json.dumps({"type": "resume"}))  # not stopped: nothing to resume
        err = read_until(ws, {"error"}, seen)
    assert "cannot be resumed" in err["message"]
    assert not any(e["type"] == "resumed" for e in seen)
    assert _record(rid)["meta"][q["field_id"]]["status"] == "pending"
