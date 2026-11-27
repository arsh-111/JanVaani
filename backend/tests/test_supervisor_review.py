"""Supervisor review queue: which answers need a look, Confirm / Correct (audited, works after submit), the list's
'to review' counts, and abandoned drafts kept out of the default list."""
import json
from datetime import datetime, timedelta, timezone

from app.db import AuditLog, Correction, Record, get_db
from app.review import is_draft

from .test_integration import client, login, read_until  # noqa: F401  (fixture re-use)


def _hdr(token):
    return {"Authorization": f"Bearer {token}"}


def _interview_with_review_items(client):  # noqa: F811
    """A finished interview: name answered, everything else marked for review via Stop -> Review now."""
    asha = login(client)
    rid = client.post("/api/sessions", json={"lang": "mr"}, headers=_hdr(asha)).json()["record_id"]
    seen: list[dict] = []
    with client.websocket_connect(f"/ws/session/{rid}?token={asha}&lang=mr&conv=auto&mode=auto") as ws:
        read_until(ws, {"question"}, seen)
        ws.send_text(json.dumps({"type": "utterance", "text": "माझं नाव सुनीता पाटील आहे"}))
        read_until(ws, {"answer_extracted"}, seen)
        ws.send_text(json.dumps({"type": "finish", "force": True}))
        read_until(ws, {"done"}, seen)
    return asha, rid


def test_needs_look_items_and_list_counts(client):  # noqa: F811
    asha, rid = _interview_with_review_items(client)
    sup = login(client, "supervisor", "super123")
    view = client.get(f"/api/records/{rid}?lang=en", headers=_hdr(sup)).json()
    looks = {i["field_id"]: i["needs_look"] for i in view["items"] if i["needs_look"]}
    assert looks.get("age") == "missing" and "name" not in looks
    rows = client.get("/api/records?view=review", headers=_hdr(sup)).json()
    row = next(r for r in rows if r["id"] == rid)
    assert row["to_review"] == len(looks) and row["draft"] is False


def test_supervisor_corrects_and_confirms_even_after_submit(client):  # noqa: F811
    asha, rid = _interview_with_review_items(client)
    with get_db() as db:  # the ASHA submitted; the low-confidence name is still open for the supervisor
        rec = db.get(Record, rid)
        meta = {k: dict(v) for k, v in rec.field_meta.items()}
        meta["name"]["confidence"] = 0.7
        rec.field_meta, rec.locked, rec.status = meta, True, "submitted"
        db.commit()
    sup = login(client, "supervisor", "super123")
    assert client.post(f"/api/records/{rid}/review", headers=_hdr(asha), json={"field_id": "age", "action": "correct",
                                                                            "value": 52}).status_code == 403
    bad = client.post(f"/api/records/{rid}/review", headers=_hdr(sup), json={"field_id": "age", "action": "correct", "value": 230})
    assert bad.status_code == 422  # same validation as the interview
    v = client.post(f"/api/records/{rid}/review", headers=_hdr(sup), json={"field_id": "age", "action": "correct", "value": 52}).json()
    age = next(i for i in v["items"] if i["field_id"] == "age")
    assert age["value"] == 52 and age["status"] == "reviewed" and age["needs_look"] is None and v["answers"]["a1_age"] == 2
    v = client.post(f"/api/records/{rid}/review", headers=_hdr(sup), json={"field_id": "name", "action": "confirm"}).json()
    name = next(i for i in v["items"] if i["field_id"] == "name")
    assert name["value"] == "सुनीता पाटील" and name["needs_look"] is None and name["reviewed_by"]
    assert client.post(f"/api/records/{rid}/review", headers=_hdr(sup),
                       json={"field_id": "telephone", "action": "confirm"}).status_code == 422  # nothing to confirm
    with get_db() as db:
        assert db.query(Correction).filter_by(record_id=rid, field_id="age").one().new_value == 52
        acts = [a.action for a in db.query(AuditLog).filter_by(record_id=rid)]
        assert "review_correct" in acts and "review_confirm" in acts
    pdf = client.get(f"/api/records/{rid}/pdf?token={sup}")
    assert pdf.status_code == 200  # the official PDF follows the corrected answers


def test_abandoned_drafts_are_kept_out_of_the_default_list(client):  # noqa: F811
    asha = login(client)
    rid = client.post("/api/sessions", json={"lang": "mr"}, headers=_hdr(asha)).json()["record_id"]
    with get_db() as db:
        db.get(Record, rid).updated_at = datetime.now(timezone.utc) - timedelta(days=2)
        db.commit()
    sup = login(client, "supervisor", "super123")
    assert rid not in {r["id"] for r in client.get("/api/records?view=all", headers=_hdr(sup)).json()}
    assert rid not in {r["id"] for r in client.get("/api/records?view=review", headers=_hdr(sup)).json()}
    assert rid in {r["id"] for r in client.get("/api/records?view=drafts", headers=_hdr(sup)).json()}


def test_draft_rule():
    now = datetime(2026, 11, 27, tzinfo=timezone.utc)
    assert is_draft("in_progress", now - timedelta(hours=25), now)
    assert not is_draft("in_progress", now - timedelta(hours=2), now)
    assert not is_draft("submitted", now - timedelta(days=9), now)
