"""Language detection + code-switching: the respondent may move between Marathi, Hindi and English mid-interview."""
import json

import pytest

from app.extraction import extract
from app.langdetect import detect

from .test_integration import client, login, read_until  # noqa: F401  (fixture re-use)


@pytest.mark.parametrize("text,lang", [
    ("मी बावन्न वर्षांची आहे", "mr"), ("माझं नाव सुनीता आहे", "mr"), ("नाही", "mr"), ("कधीच नाही", "mr"),
    ("मेरी उम्र बावन साल है", "hi"), ("नहीं", "hi"), ("हाँ", "hi"), ("कभी नहीं", "hi"), ("लकड़ी और गैस", "hi"),
    ("I am fifty two years old", "en"), ("no", "en"), ("yes", "en"),
    ("haan mujhe khansi hai", "hi"), ("mala khokla aahe", "mr"),
])
def test_detects_language(text, lang):
    assert detect(text)["lang"] == lang


def test_numbers_only_is_undecided():
    assert detect("52")["lang"] is None


def test_code_mixed_is_flagged():
    d = detect("हाँ, I have cough for two weeks")
    assert d["mixed"] and set(d["languages"]) == {"hi", "en"} and d["lang"] == "en"
    d = detect("yes, वडिलांना BP आहे")
    assert d["mixed"] and "mr" in d["languages"]


@pytest.mark.parametrize("fid,text,value", [
    ("age", "मेरी age 52 years है", 52), ("age", "माझं वय fifty two आहे", 52),
    ("b1_cough_2wk", "yes, three weeks cough आहे", "Y"), ("b1_cough_2wk", "हाँ, तीन हफ्ते से खांसी है", "Y"),
    ("a3_alcohol", "नहीं, I don't drink", "N"), ("a2_tobacco", "daily गुटखा खाता हूँ", "daily"),
    ("c_cooking_fuel", "firewood आणि गॅस", ["firewood", "lpg"]), ("b1_fits", "nahi", "N"),
    ("a6_family_history", "हाँ, पिताजी को sugar है", "Y"),
])
def test_extracts_meaning_from_code_mixed_speech(fid, text, value):
    r = extract(fid, text)
    assert (r.status, r.value) == ("ok", value)


def _session(client, conv="auto", lang="mr"):  # noqa: F811
    token = login(client)
    hdr = {"Authorization": f"Bearer {token}"}
    rid = client.post("/api/sessions", json={"lang": lang}, headers=hdr).json()["record_id"]
    return token, rid


def test_auto_mode_follows_respondent_switching_to_hindi(client):  # noqa: F811
    token, rid = _session(client)
    seen: list[dict] = []
    with client.websocket_connect(f"/ws/session/{rid}?token={token}&lang=mr&conv=auto&mode=auto") as ws:
        lang_ev = read_until(ws, {"language"}, seen)
        assert lang_ev["active"] == "mr" and lang_ev["mode"] == "auto"
        q = read_until(ws, {"question"}, seen)
        assert q["lang"] == "mr" and set(q["texts"]) == {"mr", "hi", "en"}
        # one short Hindi answer does not flip the interview (hysteresis)...
        ws.send_text(json.dumps({"type": "utterance", "text": "सुनीता है"}))
        tr = read_until(ws, {"final_transcript"}, seen)
        assert tr["lang"] == "hi"
        q = read_until(ws, {"question"}, seen)
        assert q["lang"] == "mr"
        # ...a second consecutive Hindi answer does
        ws.send_text(json.dumps({"type": "utterance", "text": "नहीं, अभी नहीं"}))
        sw = read_until(ws, {"language"}, seen)
        assert sw["switched"] and sw["active"] == "hi" and sw["previous"] == "mr"
        q = read_until(ws, {"question"}, seen)
        assert q["lang"] == "hi" and q["text"] == q["texts"]["hi"]
        # re-asks are now spoken in Hindi, and English code-mixing is still understood
        ws.send_text(json.dumps({"type": "utterance", "text": "hello"}))
        rq = read_until(ws, {"reask"}, seen)
        assert rq["lang"] == "hi" and rq["text"] == rq["texts"]["hi"]
        ws.send_text(json.dumps({"type": "utterance", "text": "मेरी age 52 years है"}))
        ans = read_until(ws, {"answer_extracted"}, seen)
        assert ans["value"] == 52 and set(ans["displays"]) == {"mr", "hi", "en"}


def test_fixed_mode_never_switches(client):  # noqa: F811
    token, rid = _session(client, conv="en", lang="en")
    seen: list[dict] = []
    with client.websocket_connect(f"/ws/session/{rid}?token={token}&lang=en&conv=en&mode=auto") as ws:
        read_until(ws, {"question"}, seen)
        for text in ("मेरा नाम सुनीता पाटिल है", "नहीं, अभी नहीं", "मेरी उम्र बावन साल है"):
            ws.send_text(json.dumps({"type": "utterance", "text": text}))
            q = read_until(ws, {"question", "reask"}, seen)
            assert q.get("lang", "en") == "en"
    assert not any(e["type"] == "language" and e["switched"] for e in seen)


def test_worker_can_change_conversation_language_mid_session(client):  # noqa: F811
    token, rid = _session(client)
    seen: list[dict] = []
    with client.websocket_connect(f"/ws/session/{rid}?token={token}&lang=mr&conv=auto&mode=auto") as ws:
        read_until(ws, {"question"}, seen)
        ws.send_text(json.dumps({"type": "conv_lang", "mode": "en"}))
        ev = read_until(ws, {"language"}, seen)
        assert ev["active"] == "en" and ev["mode"] == "en" and ev["switched"]
        q = read_until(ws, {"question"}, seen)
        assert q["lang"] == "en" and q["text"].startswith("What is your full name")


def test_full_sentence_in_new_language_switches_at_once(client):  # noqa: F811
    token, rid = _session(client)
    seen: list[dict] = []
    with client.websocket_connect(f"/ws/session/{rid}?token={token}&lang=mr&conv=auto&mode=auto") as ws:
        read_until(ws, {"question"}, seen)
        ws.send_text(json.dumps({"type": "utterance", "text": "My name is Sunita Patil and I am from Shivapur"}))
        sw = read_until(ws, {"language"}, seen)
        assert sw["active"] == "en" and sw["switched"]
