"""End-to-end: complete mock CBAC session over the WebSocket -> re-ask on a wrong answer -> review edit -> PDF -> submit."""
import json
import os

import pytest
from fastapi.testclient import TestClient

from app.forms import LANGS, load_form, phrase

os.environ["MOCK_STT_WORD_DELAY"] = "0"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from app import config

    monkeypatch.setattr(config.settings, "database_url", f"sqlite:///{tmp_path / 'it.db'}")
    from app.main import app

    with TestClient(app) as c:
        yield c


def login(client, username="asha", password="asha123"):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def read_until(ws, types, seen, limit=200):
    for _ in range(limit):
        ev = ws.receive_json()
        seen.append(ev)
        if ev["type"] in types:
            return ev
    raise AssertionError(f"never got {types}")


def events_until_pong(ws):
    """Collect events from the preceding WebSocket request through its synchronous completion."""
    ws.send_json({"type": "ping"})
    events = []
    while (event := ws.receive_json())["type"] != "pong":
        events.append(event)
    return events


def turn_event_types(events):
    return [e["type"] for e in events if e["type"] not in {"speech_start", "partial_transcript", "speech_end"}]


def test_health_and_form_without_keys(client):
    h = client.get("/api/health").json()
    assert h["status"] == "ok" and h["mock"] is True and h["stt"]["active"] == "mock"
    form = client.get("/api/form").json()
    assert len(form["fields"]) >= 40


def test_login_rejects_bad_password(client):
    assert client.post("/api/auth/login", json={"username": "asha", "password": "x"}).status_code == 401


def test_full_mock_session_to_pdf_and_submit(client):
    fixtures = client.get("/api/mock/fixtures").json()["samples"]
    token = login(client)
    hdr = {"Authorization": f"Bearer {token}"}
    rid = client.post("/api/sessions", json={"lang": "mr"}, headers=hdr).json()["record_id"]
    seen: list[dict] = []
    wrong_sent = False
    reask_seen = None

    with client.websocket_connect(f"/ws/session/{rid}?token={token}&lang=mr&mode=auto") as ws:
        progress = read_until(ws, {"progress"}, seen)
        assert progress["answered"] == 6  # general info prefilled from the ASHA profile
        ev = read_until(ws, {"question", "done"}, seen)
        while ev["type"] != "done":
            fid = ev["field_id"]
            if fid == "age" and not wrong_sent:
                ws.send_text(json.dumps({"type": "utterance", "text": "hello"}))
                wrong_sent = True
                reask_seen = read_until(ws, {"reask"}, seen)
                assert reask_seen["field_id"] == "age"
                fail = next(e for e in seen if e["type"] == "validation_failed")
                assert fail["issues"][0]["code"] == "invalid"
            text = fixtures[fid]["mr"][0]
            ws.send_text(json.dumps({"type": "utterance", "text": text}))
            ev = read_until(ws, {"question", "done", "reask", "manual_entry"}, seen)
            assert ev["type"] in ("question", "done"), (fid, text, ev)
        done = ev

    assert reask_seen is not None
    assert done["issues"] == []
    types = {e["type"] for e in seen}
    assert {"partial_transcript", "final_transcript", "answer_extracted", "validation_failed", "reask",
            "progress", "done"} <= types
    last_progress = [e for e in seen if e["type"] == "progress"][-1]
    assert last_progress["remaining"] == 0 and last_progress["percent"] == 100
    assert done["answers"]["age"] == 52 and done["answers"]["sex"] == "F"
    assert done["score"]["total"] >= 0

    # review: edit one field (correction is logged)
    r = client.patch(f"/api/records/{rid}", json={"answers": {"address": "House 14, Shivapur"}}, headers=hdr)
    assert r.status_code == 200 and r.json()["answers"]["address"] == "House 14, Shivapur"
    bad = client.patch(f"/api/records/{rid}", json={"answers": {"age": "hello"}}, headers=hdr).json()
    assert bad["patch_errors"][0]["code"] == "invalid" and bad["answers"]["age"] == 52

    try:  # the official PDF is filled with PyMuPDF (always present in Docker; may be blocked on a dev host)
        import pymupdf
    except ImportError:
        pymupdf = None
    if pymupdf:
        pdf = client.get(f"/api/records/{rid}/pdf?token={token}")
        assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
        doc = pymupdf.open(stream=pdf.content, filetype="pdf")
        assert doc.page_count == 4  # the official document (cover letter + form), not a recreation
        assert "House 14, Shivapur" in doc[2].get_text()

    sub = client.post(f"/api/records/{rid}/submit", headers=hdr)
    assert sub.status_code == 200 and sub.json()["locked"] is True
    assert client.patch(f"/api/records/{rid}", json={"answers": {"address": "x"}}, headers=hdr).status_code == 409

    # supervisor sees the record and the audit trail
    stoken = login(client, "supervisor", "super123")
    sh = {"Authorization": f"Bearer {stoken}"}
    assert any(r["id"] == rid for r in client.get("/api/records", headers=sh).json())
    actions = {a["action"] for a in client.get("/api/audit", headers=sh).json()}
    assert {"login", "session_start", "edit", "submit"} <= actions
    assert client.get("/api/audit", headers=hdr).status_code == 403


def test_submit_blocked_when_incomplete(client):
    token = login(client)
    hdr = {"Authorization": f"Bearer {token}"}
    rid = client.post("/api/sessions", json={"lang": "en"}, headers=hdr).json()["record_id"]
    r = client.post(f"/api/records/{rid}/submit", headers=hdr)
    assert r.status_code == 422


def test_three_reasks_then_manual_entry(client):
    token = login(client)
    hdr = {"Authorization": f"Bearer {token}"}
    rid = client.post("/api/sessions", json={"lang": "en"}, headers=hdr).json()["record_id"]
    seen: list[dict] = []
    with client.websocket_connect(f"/ws/session/{rid}?token={token}&lang=en&mode=auto") as ws:
        q = read_until(ws, {"question"}, seen)
        assert q["field_id"] == "name"
        ws.send_text(json.dumps({"type": "goto", "field_id": "age"}))
        assert read_until(ws, {"question"}, seen)["field_id"] == "age"
        for i in range(3):
            ws.send_text(json.dumps({"type": "utterance", "text": "hello"}))
            ev = read_until(ws, {"reask"}, seen)
            assert ev["attempt"] == i + 1
        ws.send_text(json.dumps({"type": "utterance", "text": "hello"}))
        events = events_until_pong(ws)
        assert turn_event_types(events) == ["final_transcript", "validation_failed", "manual_entry"]
        assert next(e for e in events if e["type"] == "manual_entry")["field_id"] == "age"

        ws.send_text(json.dumps({"type": "manual", "field_id": "age", "value": "47"}))
        events = events_until_pong(ws)
        assert [e["type"] for e in events] == ["answer_extracted", "progress", "pdf_updated", "question"]
        extracted, _, _, nxt = events
        assert extracted["field_id"] == "age" and extracted["value"] == 47 and extracted["method"] == "manual"
        assert extracted["transcript"] == "47" and extracted["score"]["items"]["a1_age"] == 1
        assert nxt["field_id"] == "health_insurance_scheme"

        # low confidence -> do not extract, ask to repeat
        ws.send_text(json.dumps({"type": "utterance", "text": "[noisy] female"}))
        ev = read_until(ws, {"reask"}, seen)
        assert ev["kind"] == "low_confidence" and ev["field_id"] == nxt["field_id"]
    rec = client.get(f"/api/records/{rid}", headers=hdr).json()
    assert "manual_entry" in rec["flags"]
    assert rec["answers"]["age"] == 47 and rec["answers"]["a1_age"] == 1
    assert next(item for item in rec["items"] if item["field_id"] == "age")["status"] == "manual"


def test_spoken_age_publishes_derived_score_and_localized_warning(client):
    token = login(client)
    hdr = {"Authorization": f"Bearer {token}"}
    rid = client.post("/api/sessions", json={"lang": "mr"}, headers=hdr).json()["record_id"]
    text = "माझं वय २७ वर्षे आहे"

    with client.websocket_connect(f"/ws/session/{rid}?token={token}&lang=mr&conv=mr&mode=auto") as ws:
        read_until(ws, {"question"}, [])
        ws.send_json({"type": "goto", "field_id": "age"})
        assert read_until(ws, {"question"}, [])["field_id"] == "age"
        ws.send_json({"type": "utterance", "text": text})
        events = events_until_pong(ws)

    assert turn_event_types(events) == ["final_transcript", "answer_extracted", "progress", "pdf_updated", "question"]
    extracted = next(e for e in events if e["type"] == "answer_extracted")
    assert extracted["field_id"] == "age" and extracted["value"] == 27 and extracted["method"] == "rule"
    assert extracted["transcript"] == text and extracted["score"]["items"]["a1_age"] == 0
    assert extracted["labels"] == load_form()["by_id"]["age"]["label"]
    assert set(extracted["displays"]) == set(LANGS) and extracted["display"] == extracted["displays"]["mr"]
    assert len(extracted["warnings"]) == 1
    warning = extracted["warnings"][0]
    assert warning["code"] == "outside_target" and warning["message"] == phrase("mr", "warn_age_below_30")

    rec = client.get(f"/api/records/{rid}", headers=hdr).json()
    assert rec["answers"]["age"] == 27 and rec["answers"]["a1_age"] == 0
    age = next(item for item in rec["items"] if item["field_id"] == "age")
    assert age["transcript"] == text and age["extracted"]["value"] == 27


@pytest.mark.parametrize("message,method", [
    ({"type": "utterance", "text": "male"}, "rule"),
    ({"type": "manual", "field_id": "sex", "value": "M"}, "manual"),
])
def test_sex_change_clears_b2_before_publishing_score_and_progress(client, message, method):
    from app.db import Record, get_db

    token = login(client)
    hdr = {"Authorization": f"Bearer {token}"}
    rid = client.post("/api/sessions", json={"lang": "en"}, headers=hdr).json()["record_id"]
    lump = "b2_breast_lump"
    shape = "b2_breast_shape"

    with client.websocket_connect(f"/ws/session/{rid}?token={token}&lang=en&conv=en&mode=manual") as ws:
        read_until(ws, {"awaiting"}, [])
        ws.send_json({"type": "manual", "field_id": "sex", "value": "F"})
        events_until_pong(ws)
        ws.send_json({"type": "goto", "field_id": lump})
        assert read_until(ws, {"question"}, [])["field_id"] == lump
        ws.send_json({"type": "utterance", "text": "yes"})
        events = events_until_pong(ws)
        extracted = next(e for e in events if e["type"] == "answer_extracted")
        assert extracted["score"]["symptom_yes"] == [lump]
        progress_before = next(e for e in events if e["type"] == "progress")

        ws.send_json({"type": "goto", "field_id": shape})
        assert read_until(ws, {"question"}, [])["field_id"] == shape
        ws.send_json({"type": "utterance", "text": "unrelated"})
        assert turn_event_types(events_until_pong(ws)) == ["final_transcript", "validation_failed", "reask"]
        with get_db() as db:
            assert db.get(Record, rid).field_meta[shape]["transcript"] == "unrelated"

        ws.send_json({"type": "goto", "field_id": "sex"})
        assert read_until(ws, {"question"}, [])["field_id"] == "sex"
        ws.send_json(message)
        events = events_until_pong(ws)

    prefix = ["final_transcript"] if method == "rule" else []
    assert turn_event_types(events) == [*prefix, "answer_extracted", "progress", "pdf_updated", "awaiting"]
    extracted = next(e for e in events if e["type"] == "answer_extracted")
    assert extracted["method"] == method and extracted["value"] == "M"
    assert extracted["score"]["symptom_yes"] == []
    progress = next(e for e in events if e["type"] == "progress")
    b2_count = sum(field["section"] == "B2" for field in load_form()["fields"])
    assert progress["total"] == progress_before["total"] - b2_count
    assert progress["answered"] == progress_before["answered"] - 1
    with get_db() as db:
        rec = db.get(Record, rid)
        assert rec.answers["sex"] == "M" and lump not in rec.answers
        assert lump not in rec.field_meta and shape not in rec.field_meta


def test_next_command_on_optional_field_counts_as_answered(client):
    token = login(client)
    hdr = {"Authorization": f"Bearer {token}"}
    rid = client.post("/api/sessions", json={"lang": "en"}, headers=hdr).json()["record_id"]
    seen: list[dict] = []
    with client.websocket_connect(f"/ws/session/{rid}?token={token}&lang=en&mode=auto") as ws:
        read_until(ws, {"question"}, seen)
        ws.send_text(json.dumps({"type": "goto", "field_id": "identifier"}))
        read_until(ws, {"question"}, seen)
        before = [e for e in seen if e["type"] == "progress"][-1]["answered"]
        ws.send_text(json.dumps({"type": "utterance", "text": "next"}))
        prog = read_until(ws, {"progress"}, seen)
        assert prog["answered"] == before + 1
        assert read_until(ws, {"question"}, seen)["field_id"] != "identifier"
