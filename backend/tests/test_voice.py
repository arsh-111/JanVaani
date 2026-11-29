"""How JanVaani sounds: Sarvam's default voice (configurable per language), and questions spoken with that language's natural
lead-ins (greeting, connectors, "let's continue in Hindi") while the screen and the form keep the plain wording."""
import json

from app.forms import phrase
from app.providers.sarvam import SarvamTTS, voice_for

from .test_integration import client, login, read_until  # noqa: F401  (fixture re-use)


def test_sarvam_uses_its_default_voice_unless_configured():
    body = SarvamTTS("k").request_body("तुमचे वय किती?", "mr")
    assert body == {"text": "तुमचे वय किती?", "language_code": "mr-IN", "model": "bulbul:v3"}


def test_voice_can_be_overridden_per_language(monkeypatch):
    monkeypatch.setenv("SARVAM_TTS_SPEAKER_HI", "Suhani")
    monkeypatch.setenv("SARVAM_TTS_PACE_HI", "0.9")
    assert voice_for("hi")["speaker"] == "suhani" and voice_for("hi")["pace"] == 0.9


def test_auto_mode_speaks_questions_with_natural_lead_ins_and_follows_a_language_switch(client):  # noqa: F811
    token = login(client)
    rid = client.post("/api/sessions", json={"lang": "mr"}, headers={"Authorization": f"Bearer {token}"}).json()["record_id"]
    seen: list[dict] = []
    with client.websocket_connect(f"/ws/session/{rid}?token={token}&lang=mr&conv=auto&mode=auto") as ws:
        q1 = read_until(ws, {"question"}, seen)
        # first question: a greeting, then the form wording; the screen text stays the plain question
        assert q1["spoken"]["mr"] == f"{phrase('mr', 'lead_first')} {q1['texts']['mr']}"
        assert q1["text"] == q1["texts"]["mr"] and set(q1["spoken"]) == {"mr", "hi", "en"}
        # the family answers in Hindi twice: JanVaani switches and says so before the next question
        ws.send_text(json.dumps({"type": "utterance", "text": "मेरा नाम सुनीता पाटिल है"}))
        read_until(ws, {"language"}, seen)
        q2 = read_until(ws, {"question"}, seen)
        assert q2["lang"] == "hi"
        assert q2["spoken"]["hi"] == f"{phrase('hi', 'lead_switch')} {q2['texts']['hi']}"
        ws.send_text(json.dumps({"type": "utterance", "text": "नहीं, अभी आधार नंबर नहीं है"}))
        q3 = read_until(ws, {"question"}, seen)
        leads = phrase("hi", "lead_next").split("|")
        assert any(q3["spoken"]["hi"] == f"{lead} {q3['texts']['hi']}" for lead in leads)
        assert q3["spoken"]["hi"] != q3["texts"]["hi"]  # not read out bluntly


def test_listen_mode_questions_are_not_spoken(client):  # noqa: F811
    token = login(client)
    rid = client.post("/api/sessions", json={"lang": "mr"}, headers={"Authorization": f"Bearer {token}"}).json()["record_id"]
    seen: list[dict] = []
    with client.websocket_connect(f"/ws/session/{rid}?token={token}&lang=mr&conv=auto&mode=manual") as ws:
        read_until(ws, {"awaiting"}, seen)
        client_q = {"type": "goto", "field_id": "age"}
        ws.send_text(json.dumps(client_q))
        q = read_until(ws, {"question"}, seen)
        assert q["source"] != "JanVaani" and "spoken" not in q
