"""Supervisor removes an interview permanently (with everything linked to it); ASHAs cannot; open interviews are
protected; the audit log records the removal without content."""
import json

from sqlalchemy import select

from app.db import AuditLog, Correction, ExtractedAnswer, Record, Transcript, get_db
from app.main import AUDIO_DIR

from .test_integration import client, login, read_until  # noqa: F401  (fixture re-use)


def _hdr(t):
    return {"Authorization": f"Bearer {t}"}


def _interview(client):  # noqa: F811
    asha = login(client)
    rid = client.post("/api/sessions", json={"lang": "mr"}, headers=_hdr(asha)).json()["record_id"]
    seen: list[dict] = []
    with client.websocket_connect(f"/ws/session/{rid}?token={asha}&lang=mr&conv=auto&mode=auto") as ws:
        read_until(ws, {"question"}, seen)
        ws.send_text(json.dumps({"type": "utterance", "text": "माझं नाव सुनीता पाटील आहे"}))
        read_until(ws, {"answer_extracted"}, seen)
    client.patch(f"/api/records/{rid}", headers=_hdr(asha), json={"answers": {"age": 52}})  # a correction row
    return asha, rid


def test_supervisor_removes_a_record_and_everything_linked(client):  # noqa: F811
    asha, rid = _interview(client)
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    audio = AUDIO_DIR / f"{rid}-123.pcm"
    audio.write_bytes(b"\0" * 10)
    sup = login(client, "supervisor", "super123")
    with get_db() as db:
        assert db.scalars(select(Transcript).where(Transcript.record_id == rid)).first()
    assert client.delete(f"/api/records/{rid}", headers=_hdr(asha)).status_code == 403  # not for ASHAs
    assert client.delete(f"/api/records/{rid}", headers=_hdr(sup)).status_code == 204
    with get_db() as db:
        assert db.get(Record, rid) is None
        for model in (Transcript, ExtractedAnswer, Correction):
            assert not db.scalars(select(model).where(model.record_id == rid)).first()
        entry = db.scalars(select(AuditLog).where(AuditLog.action == "record_removed")).one()
        assert entry.record_id == rid and "सुनीता" not in json.dumps(entry.detail, ensure_ascii=False)
    assert not audio.exists()
    assert rid not in {r["id"] for r in client.get("/api/records?view=all", headers=_hdr(sup)).json()}
    assert client.get(f"/api/records/{rid}", headers=_hdr(sup)).status_code == 404
    assert client.delete(f"/api/records/{rid}", headers=_hdr(sup)).status_code == 404


def test_an_interview_open_on_a_device_cannot_be_removed(client):  # noqa: F811
    asha = login(client)
    rid = client.post("/api/sessions", json={"lang": "mr"}, headers=_hdr(asha)).json()["record_id"]
    sup = login(client, "supervisor", "super123")
    seen: list[dict] = []
    with client.websocket_connect(f"/ws/session/{rid}?token={asha}&lang=mr&conv=auto&mode=manual") as ws:
        read_until(ws, {"awaiting"}, seen)
        r = client.delete(f"/api/records/{rid}", headers=_hdr(sup))
        assert r.status_code == 409 and r.json()["detail"]["code"] == "record_in_use"
    assert client.delete(f"/api/records/{rid}", headers=_hdr(sup)).status_code == 204  # once closed it can be
