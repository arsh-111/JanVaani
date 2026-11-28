"""Stop pauses at once: while the Stop dialog is open nothing more is heard, asked or advanced. Continue carries on
with the same question; Review now still goes to the review; Resume after that clears the pause."""
import json

from .test_integration import client, login, read_until  # noqa: F401  (fixture re-use)

MOVES_ON = {"question", "reask", "manual_entry", "awaiting", "answer_extracted", "final_transcript", "partial_transcript"}


def _start(client):  # noqa: F811
    token = login(client)
    rid = client.post("/api/sessions", json={"lang": "en"}, headers={"Authorization": f"Bearer {token}"}).json()["record_id"]
    return token, rid


def _status(rid, fid):
    from app.db import Record, get_db
    with get_db() as db:
        return (db.get(Record, rid).field_meta or {}).get(fid, {}).get("status")


def test_speech_after_stop_is_ignored_and_continue_asks_the_same_question(client):  # noqa: F811
    token, rid = _start(client)
    seen: list[dict] = []
    with client.websocket_connect(f"/ws/session/{rid}?token={token}&lang=en&conv=en&mode=auto") as ws:
        q = read_until(ws, {"question"}, seen)
        ws.send_text(json.dumps({"type": "pause"}))
        read_until(ws, {"paused"}, seen)
        mark = len(seen)
        # the respondent keeps talking after Stop: an answer for the open question and a "next" command
        ws.send_text(json.dumps({"type": "utterance", "text": "Kavita Pawar, 42 years"}))
        ws.send_text(json.dumps({"type": "utterance", "text": "next"}))
        ws.send_text(json.dumps({"type": "unpause"}))
        read_until(ws, {"unpaused"}, seen)
        held = [e["type"] for e in seen[mark:] if e["type"] in MOVES_ON]
        again = read_until(ws, {"question"}, seen)
    assert held == []  # nothing was heard, extracted or asked while paused
    assert again["field_id"] == q["field_id"]  # Continue: the same question again
    assert _status(rid, q["field_id"]) in (None, "pending")


def test_review_now_after_stop_then_resume_clears_the_pause(client):  # noqa: F811
    token, rid = _start(client)
    seen: list[dict] = []
    with client.websocket_connect(f"/ws/session/{rid}?token={token}&lang=en&conv=en&mode=auto") as ws:
        q = read_until(ws, {"question"}, seen)
        ws.send_text(json.dumps({"type": "pause"}))
        read_until(ws, {"paused"}, seen)
        ws.send_text(json.dumps({"type": "finish", "force": True}))
        read_until(ws, {"done"}, seen)  # the review still opens while paused
        ws.send_text(json.dumps({"type": "resume"}))
        read_until(ws, {"resumed"}, seen)
        again = read_until(ws, {"question", "done"}, seen)
    assert again["type"] == "question" and again["field_id"] == q["field_id"]


def test_listen_mode_continue_goes_back_to_waiting_for_the_asha(client):  # noqa: F811
    token, rid = _start(client)
    seen: list[dict] = []
    with client.websocket_connect(f"/ws/session/{rid}?token={token}&lang=en&conv=en&mode=manual") as ws:
        read_until(ws, {"awaiting"}, seen)
        ws.send_text(json.dumps({"type": "pause"}))
        read_until(ws, {"paused"}, seen)
        ws.send_text(json.dumps({"type": "utterance", "text": "What is your name?"}))
        ws.send_text(json.dumps({"type": "unpause"}))
        read_until(ws, {"unpaused"}, seen)
        ev = read_until(ws, {"awaiting", "question"}, seen)
    assert ev["type"] == "awaiting"  # the question asked during the pause was not picked up
