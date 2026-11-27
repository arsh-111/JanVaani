"""How Janwani sounds: a different Sarvam voice per language, and questions spoken with that language's natural
lead-ins (greeting, connectors, "let's continue in Hindi") while the screen and the form keep the plain wording."""
import json

from app.forms import phrase
from app.providers.sarvam import SarvamTTS, voice_for

from .test_integration import client, login, read_until  # noqa: F401  (fixture re-use)


def test_each_language_has_its_own_sarvam_voice():
    voices = {lang: voice_for(lang) for lang in ("mr", "hi", "en")}
    assert len({v["speaker"] for v in voices.values()}) == 3
    body = SarvamTTS("k").request_body("तुमचे वय किती?", "mr")
    assert body["language_code"] == "mr-IN" and body["speaker"] == voices["mr"]["speaker"]
    assert body["enable_preprocessing"] is True and 0.5 <= body["pace"] <= 2.0 and 0.01 <= body["temperature"] <= 1.0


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
        # the family answers in Hindi twice: Janwani switches and says so before the next question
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
        assert q["source"] != "janwani" and "spoken" not in q
