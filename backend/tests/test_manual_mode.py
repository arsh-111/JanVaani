"""Manual (listen) mode: JanVaani listens to an ASHA <-> family conversation, works out who said what, and maps the
family's answers to the question the ASHA asked. It never speaks and never posts questions of its own."""
import json

import pytest

from app.dialogue import classify, split_turns

from .test_integration import client, events_until_pong, login, turn_event_types  # noqa: F401  (fixture re-use)


# ---------------------------------------------------------------- classifier
@pytest.mark.parametrize("text,speaker,field", [
    ("तुमचं वय किती?", "asha", "age"),                       # paraphrase, not the form wording
    ("आपकी उम्र क्या है", "asha", "age"),
    ("How old are you?", "asha", "age"),
    ("तुम्हाला खोकला आहे का?", "asha", "b1_cough_2wk"),
    ("खांसी है क्या?", "asha", "b1_cough_2wk"),
    ("Do you smoke?", "asha", "a2_tobacco"),
    ("दारू पिता का", "asha", "a3_alcohol"),
    ("तुमचा मोबाईल नंबर सांगा", "asha", "telephone"),        # request, no question mark
    ("घरात कोणाला टीबी आहे का", "asha", "b1_family_tb"),
    ("Have you ever had TB?", "asha", "b1_tb_history"),       # not "...had fits?" despite similar wording
    ("Have you ever had fits?", "asha", "b1_fits"),
    ("बावन्न", "family", None),
    ("हो, मला खोकला आहे", "family", None),                   # an answer (not a question), even with the topic word
    ("मला शुगर पण आहे.", "family", None),                    # own diabetes is NOT "family history": never auto-mapped
    ("नमस्कार, मी आशा ताई.", "filler", None),
    ("नाही", "family", None),
    ("ठीक आहे", "filler", None),
    ("अच्छा", "filler", None),
])
def test_classify_speaker_and_question(text, speaker, field):
    c = classify(text)
    assert c["speaker"] == speaker
    if speaker == "asha":
        assert c["field_id"] == field
    elif field:
        assert c["field_id"] == field


def test_split_turns_separates_question_and_answer():
    assert split_turns("तुमचं वय किती? बावन्न वर्षे.") == ["तुमचं वय किती?", "बावन्न वर्षे."]
    assert split_turns("हो. तुम्हाला ताप आहे का? नाही.") == ["हो.", "तुम्हाला ताप आहे का?", "नाही."]
    assert split_turns("नाही. आत्ता नाही.") == ["नाही. आत्ता नाही."]  # one answer in two sentences


# ---------------------------------------------------------------- conversation over the WebSocket
def say(ws, text):
    """Send one utterance and collect every event it caused (ping/pong marks the end of processing)."""
    ws.send_text(json.dumps({"type": "utterance", "text": text}))
    return events_until_pong(ws)


def of(events, t):
    return [e for e in events if e["type"] == t]


def open_manual(client):  # noqa: F811
    token = login(client)
    hdr = {"Authorization": f"Bearer {token}"}
    rid = client.post("/api/sessions", json={"lang": "mr"}, headers=hdr).json()["record_id"]
    return token, hdr, rid


def test_manual_mode_listens_and_maps_answers(client):  # noqa: F811
    token, hdr, rid = open_manual(client)
    with client.websocket_connect(f"/ws/session/{rid}?token={token}&lang=mr&conv=mr&mode=manual") as ws:
        start = []
        while True:
            ev = ws.receive_json()
            start.append(ev)
            if ev["type"] == "awaiting":
                break
        assert not of(start, "question"), "manual mode must not ask anything by itself"
        assert of(start, "mode")[0]["mode"] == "manual"
        assert start[-1]["suggested"]["field_id"] == "name"

        # ASHA asks (paraphrased) -> JanVaani recognises the question, family answers -> mapped to name
        ev = say(ws, "तुमचं नाव काय?")
        tr = of(ev, "final_transcript")[0]
        assert tr["speaker"] == "asha" and tr["asked_field"] == "name"
        q = of(ev, "question")[0]
        assert q["field_id"] == "name" and q["source"] == "asha"
        ev = say(ws, "सुनीता पाटील")
        assert turn_event_types(ev) == ["final_transcript", "answer_extracted", "progress", "pdf_updated", "awaiting"]
        assert of(ev, "final_transcript")[0]["speaker"] == "family"
        assert of(ev, "final_transcript")[0]["mapped_to"] == "name"
        assert of(ev, "answer_extracted")[0]["value"] == "सुनीता पाटील"

        # out of order + question and answer in ONE STT segment
        ev = say(ws, "तुम्हाला खोकला आहे का? हो, तीन आठवड्यांपासून.")
        speakers = [e["speaker"] for e in of(ev, "final_transcript")]
        assert speakers == ["asha", "family"]
        assert of(ev, "answer_extracted")[0]["field_id"] == "b1_cough_2wk"
        assert of(ev, "answer_extracted")[0]["value"] == "Y"

        # filler is ignored; wrong answer -> silent hint (no spoken re-ask), then the correct answer maps
        say(ws, "तुमचं वय किती?")
        ev = say(ws, "ठीक आहे")
        assert of(ev, "final_transcript")[0]["speaker"] == "filler" and not of(ev, "answer_extracted")
        ev = say(ws, "माहित नाही")
        r = of(ev, "reask")[0]
        assert r["field_id"] == "age" and r["silent"] is True
        ev = say(ws, "बावन्न वर्षे")
        assert of(ev, "answer_extracted")[0]["value"] == 52

        # an answer with no open question is not forced anywhere ... unless it clearly names its topic
        ev = say(ws, "नाही")
        assert of(ev, "unmapped") and not of(ev, "answer_extracted")
        ev = say(ws, "मी स्त्री आहे")  # volunteered: sex
        assert turn_event_types(ev) == ["final_transcript", "answer_extracted", "progress", "pdf_updated", "awaiting"]
        tr = of(ev, "final_transcript")[0]
        assert tr["speaker"] == "family" and tr["mapped_to"] == "sex" and tr["volunteered"] is True
        extracted = of(ev, "answer_extracted")[0]
        assert extracted["field_id"] == "sex" and extracted["value"] == "F"

        # a question JanVaani cannot place -> hint with candidates, nothing mapped
        ev = say(ws, "बरं, अजून काय काय त्रास आहे?")
        assert of(ev, "unrecognised_question")

        # mislabel fix: the ASHA's question arrives as a statement; she flips it to ASHA in the UI
        ev = say(ws, "पत्ता.")
        tr = of(ev, "final_transcript")[0]
        assert tr["speaker"] == "family"
        ws.send_text(json.dumps({"type": "relabel", "transcript_id": tr["transcript_id"], "speaker": "asha"}))
        ws.send_text(json.dumps({"type": "ping"}))
        ev = []
        while (e := ws.receive_json())["type"] != "pong":
            ev.append(e)
        assert of(ev, "relabeled")[0]["speaker"] == "asha"
        assert of(ev, "question")[0]["field_id"] == "address"
        ev = say(ws, "घर क्रमांक १२, शिवापूर")
        assert of(ev, "answer_extracted")[0]["field_id"] == "address"

    rec = client.get(f"/api/records/{rid}", headers=hdr).json()
    assert rec["answers"]["name"] == "सुनीता पाटील" and rec["answers"]["age"] == 52
    assert rec["answers"]["b1_cough_2wk"] == "Y" and rec["answers"]["sex"] == "F"
    speakers = {t["text"]: t["speaker"] for t in rec["transcripts"]}
    assert speakers["तुमचं नाव काय?"] == "asha" and speakers["सुनीता पाटील"] == "family"
    assert speakers["पत्ता."] == "asha"  # correction persisted


def test_switching_to_auto_mode_makes_JanVaani_ask(client):  # noqa: F811
    token, hdr, rid = open_manual(client)
    with client.websocket_connect(f"/ws/session/{rid}?token={token}&lang=en&conv=en&mode=manual") as ws:
        while ws.receive_json()["type"] != "awaiting":
            pass
        ws.send_text(json.dumps({"type": "mode", "mode": "auto"}))
        ws.send_text(json.dumps({"type": "ping"}))
        ev = []
        while (e := ws.receive_json())["type"] != "pong":
            ev.append(e)
        q = of(ev, "question")[0]
        assert q["source"] == "JanVaani" and q["field_id"] == "name" and q["mode"] == "auto"


def test_live_observed_stt_slips(client):  # noqa: F811
    """Cases seen with real Sarvam audio: the ASHA's question transcribed without question form, and a measurement
    stated with no open question."""
    token, hdr, rid = open_manual(client)
    with client.websocket_connect(f"/ws/session/{rid}?token={token}&lang=mr&conv=mr&mode=manual") as ws:
        while ws.receive_json()["type"] != "awaiting":
            pass
        ev = say(ws, "दारू पिटका.")  # "दारू पिता का?" mis-heard: names a topic, answers nothing -> ASHA's question
        tr = of(ev, "final_transcript")[0]
        assert tr["speaker"] == "asha" and tr["asked_field"] == "a3_alcohol"
        ev = say(ws, "नाही, अजिबात नाही.")
        assert of(ev, "answer_extracted")[0]["field_id"] == "a3_alcohol"
        assert of(ev, "answer_extracted")[0]["value"] == "N"
        ev = say(ws, "मोजून बघते, 92 cm.")  # a value with a unit can only be the waist
        assert of(ev, "answer_extracted")[0]["field_id"] == "a4_waist"
        assert of(ev, "answer_extracted")[0]["value"] == 92
        ev = say(ws, "मला sugar पण आहे.")  # own diabetes: never auto-filed as family history
        assert of(ev, "unmapped") and not of(ev, "answer_extracted")
