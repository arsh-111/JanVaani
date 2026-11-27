"""Stop -> "Review now": every unanswered question is marked for review in one step and the review opens, instead
of re-asking the missing answers one at a time. Plain finish (without force) still re-asks as before."""
import json

from .test_integration import client, login, read_until  # noqa: F401  (fixture re-use)


def _start(client, mode="manual"):  # noqa: F811
    token = login(client)
    rid = client.post("/api/sessions", json={"lang": "mr"}, headers={"Authorization": f"Bearer {token}"}).json()["record_id"]
    return token, rid


def test_review_now_marks_unanswered_and_opens_review_in_one_step(client):  # noqa: F811
    token, rid = _start(client)
    seen: list[dict] = []
    with client.websocket_connect(f"/ws/session/{rid}?token={token}&lang=mr&conv=auto&mode=manual") as ws:
        read_until(ws, {"awaiting"}, seen)
        ws.send_text(json.dumps({"type": "finish", "force": True}))
        done = read_until(ws, {"done"}, seen)
    assert not any(e["type"] in ("reask", "manual_entry") for e in seen)
    required_missing = {i["field_id"] for i in done["issues"] if i["code"] == "missing"}
    assert required_missing and all(done["field_meta"][f]["status"] == "needs_review" for f in required_missing)
    assert "needs_review" in done["flags"]
    rec = client.get(f"/api/records/{rid}", headers={"Authorization": f"Bearer {token}"}).json()
    assert rec["issues"]  # submit stays blocked until required answers are filled in (Modify)
    r = client.post(f"/api/records/{rid}/submit", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 422


def test_plain_finish_still_reasks_first(client):  # noqa: F811
    token, rid = _start(client)
    seen: list[dict] = []
    with client.websocket_connect(f"/ws/session/{rid}?token={token}&lang=mr&conv=auto&mode=auto") as ws:
        read_until(ws, {"question"}, seen)
        ws.send_text(json.dumps({"type": "finish"}))
        ev = read_until(ws, {"reask", "done"}, seen)
    assert ev["type"] == "reask"
