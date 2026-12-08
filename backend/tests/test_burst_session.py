"""Deterministic bursts over the interview WebSocket and the first PDF refresh."""

import asyncio

import pytest
from sqlalchemy import select

from app.forms import load_form, load_layout

from .conftest import full_female_answers
from .test_integration import client, events_until_pong, login, read_until, turn_event_types  # noqa: F401
from .test_manual_mode import of, say


MARATHI = "माझं नाव रमेश पाटील, वय ५४, पुरुष, आणि हो रोज विडी ओढतो पण दारू नाही पीत"
MARATHI_ANSWERS = {"name": "रमेश पाटील", "age": 54, "sex": "M", "a2_tobacco": "daily", "a3_alcohol": "N"}


def open_session(client, *, lang="en", mode="auto", conv=None):  # noqa: F811
    token = login(client)
    headers = {"Authorization": f"Bearer {token}"}
    rid = client.post("/api/sessions", json={"lang": lang}, headers=headers).json()["record_id"]
    return rid, headers, f"/ws/session/{rid}?token={token}&lang={lang}&conv={conv or lang}&mode={mode}"


def goto(ws, field_id):
    ws.send_json({"type": "goto", "field_id": field_id})
    events = events_until_pong(ws)
    assert turn_event_types(events) == ["question"] and events[0]["field_id"] == field_id


def batch_values(events):
    return {event["field_id"]: event["value"] for event in of(events, "answer_extracted")}


def record_snapshot(rid):
    from app.db import ExtractedAnswer, Record, Transcript, get_db

    with get_db() as db:
        record = db.get(Record, rid)
        transcripts = db.scalars(select(Transcript).where(Transcript.record_id == rid).order_by(Transcript.id)).all()
        rows = db.scalars(select(ExtractedAnswer).where(ExtractedAnswer.record_id == rid).order_by(ExtractedAnswer.id)).all()
        return record.answers, record.field_meta, record.state, transcripts, rows


def seed_answers(rid, answers, *, skip_identifier=False):
    from app.db import Record, get_db

    with get_db() as db:
        record = db.get(Record, rid)
        record.answers = answers
        record.field_meta = {
            fid: {"status": "ok", "attempts": 0, "clarifications": 0, "value": value}
            for fid, value in answers.items()
        }
        if skip_identifier:
            record.field_meta = {**record.field_meta, "identifier": {"status": "skipped", "attempts": 0, "clarifications": 0}}
        db.commit()


def test_marathi_burst_is_committed_before_first_pdf_refresh(client, monkeypatch, tmp_path):  # noqa: F811
    import pymupdf
    from app.session import InterviewSession
    from .test_official_pdf import _ovals, _words_in

    advance = InterviewSession.advance
    allow_navigation = asyncio.Event()

    async def hold_advance(self, **kwargs):
        await asyncio.wait_for(allow_navigation.wait(), timeout=10)
        await advance(self, **kwargs)

    monkeypatch.setattr(InterviewSession, "advance", hold_advance)
    rid, headers, url = open_session(client, lang="mr")
    with client.websocket_connect(url) as ws:
        assert read_until(ws, {"question"}, [])["field_id"] == "name"
        ws.send_json({"type": "utterance", "text": MARATHI})
        ws.send_json({"type": "ping"})
        events = []
        try:
            assert read_until(ws, {"pdf_updated", "pong", "error"}, events)["type"] == "pdf_updated"
            response = client.get(f"/api/records/{rid}/pdf?lang=en", headers=headers)
            assert response.status_code == 200
            answers, meta, state, transcripts, rows = record_snapshot(rid)
            assert state["pointer"] == "name"
            assert {fid: answers[fid] for fid in MARATHI_ANSWERS} == MARATHI_ANSWERS and answers["a1_age"] == 2
        finally:
            ws.portal.call(allow_navigation.set)
        assert read_until(ws, {"pong", "error"}, events)["type"] == "pong"
        events.pop()

    assert turn_event_types(events) == [
        "final_transcript", *(["answer_extracted"] * 5), "progress", "pdf_updated", "question",
    ]
    transcript, = of(events, "final_transcript")
    tid = transcript["transcript_id"]
    assert transcript["text"] == MARATHI and transcript["speaker"] == "family" and transcript["burst"] is True
    assert transcript["mapped_fields"] == list(MARATHI_ANSWERS)
    assert transcript["mapped_to"] == transcript["field_id"] == "name" and not transcript["volunteered"]
    assert [(t.id, t.text, t.field_id) for t in transcripts] == [(tid, MARATHI, "name")]
    extracted = of(events, "answer_extracted")
    assert list(batch_values(events).items()) == list(MARATHI_ANSWERS.items())
    assert [(row.field_id, row.value, row.transcript_id) for row in rows] == [
        (fid, value, tid) for fid, value in MARATHI_ANSWERS.items()
    ]
    assert extracted[1]["derived_answers"] == {"a1_age": 2}
    for event, clause in zip(extracted, ["माझं नाव रमेश पाटील", "वय ५४", "पुरुष", "हो रोज विडी ओढतो", "दारू नाही पीत"]):
        fid = event["field_id"]
        assert event["burst"] is True and event["transcript_id"] == tid
        assert event["score"] == extracted[0]["score"] and event["score"]["total"] == 4
        assert event["transcript"] == meta[fid]["transcript"] == clause
        assert event["volunteered"] == meta[fid]["volunteered"] == (fid != "name")
    assert of(events, "progress") == [{"type": "progress", "answered": 11, "total": 36, "remaining": 25, "percent": 31}]
    assert of(events, "question")[0]["field_id"] == "identifier"

    pdf_path = tmp_path / "burst.pdf"
    pdf_path.write_bytes(response.content)
    layout = load_layout()
    with pymupdf.open(pdf_path) as pdf:
        assert pdf.page_count == 4
        page = pdf[layout["name"]["page"]]
        assert _words_in(page, layout["name"]["rect"]) == "रमेश पाटील"
        assert _words_in(page, layout["age"]["rect"]) == "54"
        assert _words_in(page, layout["sex"]["rect"]) == "Male"
        ovals = _ovals(page)
        for fid, key, score in [("a1_age", 3, 2), ("a2_tobacco", "daily", 2), ("a3_alcohol", "N", 0)]:
            marked = []
            for row in layout[fid]["rows"]:
                rect = pymupdf.Rect(row["oval"])
                target = (rect.tl + rect.br) / 2
                if any(abs(x - target.x) < 1 and abs(y - target.y) < 2 for x, y, _ in ovals):
                    marked.append(row["key"])
            assert marked == [key]
            assert _words_in(page, layout[fid]["score_rect"]) == str(score)
        assert _words_in(page, layout["_total"]["rect"]) == "4"


def test_manual_question_and_burst_create_separate_transcripts_and_await_once(client):  # noqa: F811
    rid, _, url = open_session(client, lang="mr", mode="manual")
    with client.websocket_connect(url) as ws:
        read_until(ws, {"awaiting"}, [])
        events = say(ws, "तुमचं वय किती? बावन्न वर्षे, महिला")
        assert turn_event_types(events) == [
            "final_transcript", "question", "final_transcript", "answer_extracted", "answer_extracted",
            "progress", "pdf_updated", "awaiting",
        ]
        question, = of(events, "question")
        assert question["source"] == "asha" and "spoken" not in question
        asked, family = of(events, "final_transcript")
        assert asked["speaker"] == "asha" and asked["asked_field"] == "age" and "burst" not in asked
        assert family["speaker"] == "family" and family["text"] == "बावन्न वर्षे, महिला"
        assert family["mapped_fields"] == ["age", "sex"]
        assert [e["volunteered"] for e in of(events, "answer_extracted")] == [False, True]
        assert batch_values(events) == {"age": 52, "sex": "F"}
        assert of(events, "progress")[0]["total"] == 43
    _, _, state, transcripts, rows = record_snapshot(rid)
    assert state["pointer"] is None
    assert [(t.id, t.speaker) for t in transcripts] == [(asked["transcript_id"], "asha"), (family["transcript_id"], "family")]
    assert [(row.field_id, row.transcript_id) for row in rows] == [("age", family["transcript_id"]), ("sex", family["transcript_id"])]


def test_manual_no_pointer_accepts_independently_evidenced_answers(client):  # noqa: F811
    rid, _, url = open_session(client, lang="mr", mode="manual")
    with client.websocket_connect(url) as ws:
        read_until(ws, {"awaiting"}, [])
        events = say(ws, "रोज विडी ओढतो, दारू नाही पीत")
    assert turn_event_types(events) == [
        "final_transcript", "answer_extracted", "answer_extracted", "progress", "pdf_updated", "awaiting",
    ]
    assert batch_values(events) == {"a2_tobacco": "daily", "a3_alcohol": "N"}
    transcript, = of(events, "final_transcript")
    assert transcript["mapped_to"] == "a2_tobacco" and transcript["volunteered"]
    assert all(row.transcript_id == transcript["transcript_id"] for row in record_snapshot(rid)[4])


@pytest.mark.parametrize("mode", ["manual", "auto"])
def test_every_burst_demo_from_the_fixtures_endpoint(client, mode):  # noqa: F811
    expected = {
        "mr": [(MARATHI_ANSWERS, False)],
        "hi": [({"name": "सीमा पाटिल", "age": 52, "sex": "F"}, False),
               ({"name": "मीना राव", "age": 52, "sex": "F", "telephone": "9876543210"}, True)],
        "en": [({"name": "Kavita Pawar", "age": 52, "sex": "F", "a4_waist": 88}, False)],
    }
    response = client.get("/api/mock/fixtures")
    assert response.status_code == 200
    fixtures = response.json()["bursts"]
    assert fixtures.keys() == expected.keys()
    terminal = "awaiting" if mode == "manual" else "question"
    for lang, samples in fixtures.items():
        for sample, (answers, mixed) in zip(samples, expected[lang], strict=True):
            rid, _, url = open_session(client, lang=lang, mode=mode)
            with client.websocket_connect(url) as ws:
                read_until(ws, {terminal}, [])
                events = say(ws, sample)
            assert turn_event_types(events) == [
                "final_transcript", *(["answer_extracted"] * len(answers)), "progress", "pdf_updated", terminal,
            ], (lang, sample)
            transcript, = of(events, "final_transcript")
            assert transcript["burst"] is True and transcript["text"] == sample
            assert transcript["mixed"] is mixed
            if mixed:
                assert set(transcript["languages"]) == {lang, "en"}
            assert transcript["mapped_fields"] == list(answers) and batch_values(events) == answers
            stored, _, _, transcripts, rows = record_snapshot(rid)
            assert {fid: stored[fid] for fid in answers} == answers
            assert [row.field_id for row in rows] == list(answers)
            assert len(transcripts) == 1 and all(row.transcript_id == transcripts[0].id for row in rows)


def test_volunteered_fields_leave_unattempted_pointer_open_when_auto_navigation_wraps(client):  # noqa: F811
    rid, _, url = open_session(client)
    with client.websocket_connect(url) as ws:
        read_until(ws, {"question"}, [])
        goto(ws, "identifier")
        assert of(say(ws, "next"), "question")[0]["field_id"] == "age"
        assert of(say(ws, "hello"), "reask")[0]["attempt"] == 1
        age_before = record_snapshot(rid)[1]["age"]
        events = say(ws, "My name is Kavita Pawar, female")
        assert turn_event_types(events) == [
            "final_transcript", "answer_extracted", "answer_extracted", "progress", "pdf_updated", "question",
        ]
        assert of(events, "final_transcript")[0]["mapped_to"] == "name"
        assert all(e["volunteered"] for e in of(events, "answer_extracted"))
        assert of(events, "question")[0]["field_id"] == "health_insurance_scheme"
        assert record_snapshot(rid)[1]["age"] == age_before
        goto(ws, "c_occupational")
        assert of(say(ws, "no"), "question")[0]["field_id"] == "age"


@pytest.mark.parametrize("mode,text,expected,suffix", [
    ("auto", "Age 140, female, waist 88 cm", {"sex": "F", "a4_waist": 88}, ["validation_failed", "reask"]),
    ("manual", "Age 52 or 54, female", {"sex": "F"}, ["reask"]),
])
def test_failed_pointer_publishes_siblings_then_one_existing_recovery(client, mode, text, expected, suffix):  # noqa: F811
    rid, _, url = open_session(client, mode=mode)
    with client.websocket_connect(url) as ws:
        read_until(ws, {"question"} if mode == "auto" else {"awaiting"}, [])
        goto(ws, "age")
        events = say(ws, text)
    assert turn_event_types(events) == [
        "final_transcript", *(["answer_extracted"] * len(expected)), "progress", "pdf_updated", *suffix,
    ]
    transcript, = of(events, "final_transcript")
    assert transcript["mapped_to"] == transcript["field_id"] == "age"
    assert transcript["mapped_fields"] == list(expected)
    assert batch_values(events) == expected
    reask, = of(events, "reask")
    assert reask["field_id"] == "age" and reask["attempt"] == 1 and reask["silent"] == (mode == "manual")
    answers, meta, state, _, rows = record_snapshot(rid)
    assert "age" not in answers and state["pointer"] == "age"
    assert {row.field_id: row.value for row in rows} == expected
    if mode == "auto":
        assert reask["code"] == "out_of_range" and meta["age"]["last_invalid"] == 140
        assert meta["age"]["attempts"] == 1 and meta["age"]["transcript"] == "Age 140"
    else:
        assert reask["kind"] == "clarify" and meta["age"]["clarifications"] == 1
        assert [option["value"] for option in reask["options"]] == [52, 54]


def test_retry_limit_emits_silent_manual_entry_once_after_the_batch(client):  # noqa: F811
    rid, _, url = open_session(client, mode="manual")
    with client.websocket_connect(url) as ws:
        read_until(ws, {"awaiting"}, [])
        goto(ws, "age")
        for attempt in range(1, 4):
            assert of(say(ws, "hello"), "reask")[0]["attempt"] == attempt
        events = say(ws, "Age 140, female")
    assert turn_event_types(events) == [
        "final_transcript", "answer_extracted", "progress", "pdf_updated", "validation_failed", "manual_entry",
    ]
    hint, = of(events, "manual_entry")
    assert hint["field_id"] == "age" and hint["silent"] is True
    assert record_snapshot(rid)[1]["age"]["status"] == "manual_pending"


@pytest.mark.parametrize("pointer,text,status,next_question", [
    ("identifier", "No, age 52", "skipped", "health_insurance_scheme"),
    ("name", "My name I don't know, age 52", "needs_review", "identifier"),
])
def test_pointer_skip_preserves_its_status_and_saves_siblings(client, pointer, text, status, next_question):  # noqa: F811
    rid, _, url = open_session(client)
    with client.websocket_connect(url) as ws:
        read_until(ws, {"question"}, [])
        goto(ws, pointer)
        events = say(ws, text)
    assert turn_event_types(events) == ["final_transcript", "answer_extracted", "progress", "pdf_updated", "question"]
    transcript, = of(events, "final_transcript")
    assert transcript["mapped_to"] == pointer and transcript["mapped_fields"] == ["age"]
    assert of(events, "question")[0]["field_id"] == next_question
    answers, meta, _, _, rows = record_snapshot(rid)
    assert answers["age"] == 52 and answers.get(pointer) is None and meta[pointer]["status"] == status
    assert [row.transcript_id for row in rows] == [transcript["transcript_id"]] * len(rows)
    assert [row.status for row in rows] == (["ok"] if status == "skipped" else ["ok", "dont_know"])


def test_low_confidence_is_handled_once_per_burst_and_pause_ignores_one(client):  # noqa: F811
    rid, _, url = open_session(client)
    with client.websocket_connect(url) as ws:
        read_until(ws, {"question"}, [])
        goto(ws, "age")
        ws.send_json({"type": "pause"})
        assert turn_event_types(events_until_pong(ws)) == ["paused"]
        assert say(ws, "age 52, female") == []
        ws.send_json({"type": "unpause"})
        assert turn_event_types(events_until_pong(ws)) == ["unpaused", "question"]

        for attempt in (1, 2):
            events = say(ws, "[noisy] age 52, female")
            assert turn_event_types(events) == [
                "final_transcript", *(["noise"] if attempt == 2 else []), "validation_failed", "reask",
            ]
            transcript, = of(events, "final_transcript")
            assert transcript["burst"] is True and transcript["mapped_fields"] == [] and transcript["mapped_to"] == "age"
            reask, = of(events, "reask")
            assert reask["field_id"] == "age" and reask["kind"] == "low_confidence" and reask["attempt"] == attempt
    answers, _, _, transcripts, rows = record_snapshot(rid)
    assert "age" not in answers and "sex" not in answers
    assert len(transcripts) == 2 and not rows


def test_burst_counts_as_one_language_observation_and_defers_stt_restart(client, monkeypatch):  # noqa: F811
    from app.session import InterviewSession

    restart_stt = InterviewSession.restart_stt
    restarts = []

    async def record_restart(self):
        restarts.append((self.lang, self.pointer))
        await restart_stt(self)

    monkeypatch.setattr(InterviewSession, "restart_stt", record_restart)
    _, _, url = open_session(client, lang="mr", conv="auto")
    with client.websocket_connect(url) as ws:
        read_until(ws, {"question"}, [])
        first = say(ws, "उम्र बावन, महिला")
        assert batch_values(first) == {"age": 52, "sex": "F"}
        assert of(first, "final_transcript")[0]["lang"] == "hi"
        assert of(first, "language") == [] and of(first, "question")[0]["lang"] == "mr"
        assert restarts == []

        second = say(ws, "नहीं, अभी नहीं")
        language, = of(second, "language")
        assert language["previous"] == "mr" and language["active"] == "hi" and language["switched"] is True
        assert of(second, "question")[0]["lang"] == "hi"
        assert restarts == [("hi", "health_insurance_scheme")]


def test_reconnect_keeps_answers_and_replay_does_not_extract_again(client):  # noqa: F811
    rid, _, url = open_session(client, lang="mr")
    with client.websocket_connect(url) as ws:
        read_until(ws, {"question"}, [])
        assert batch_values(say(ws, MARATHI)) == MARATHI_ANSWERS
    with client.websocket_connect(url) as ws:
        initial = []
        assert read_until(ws, {"question"}, initial)["field_id"] == "identifier"
        state, = of(initial, "state")
        assert {fid: state["answers"][fid] for fid in MARATHI_ANSWERS} == MARATHI_ANSWERS
        repeated = say(ws, MARATHI)
        assert turn_event_types(repeated) == ["final_transcript"]
        transcript, = of(repeated, "final_transcript")
        assert transcript["burst"] is True and transcript["mapped_fields"] == [] and transcript["mapped_to"] is None
    _, _, state, transcripts, rows = record_snapshot(rid)
    assert state["pointer"] == "identifier"
    assert len(transcripts) == 2 and len(rows) == 5


def test_burst_completes_interview_with_one_pdf_refresh(client):  # noqa: F811
    rid, _, url = open_session(client)
    answers = full_female_answers(a1_age=2)
    del answers["a2_tobacco"], answers["a3_alcohol"]
    seed_answers(rid, answers, skip_identifier=True)

    with client.websocket_connect(url) as ws:
        assert read_until(ws, {"question"}, [])["field_id"] == "a2_tobacco"
        events = say(ws, "I drink alcohol daily, I smoke tobacco daily. How old are you? 58")
        assert turn_event_types(events) == [
            "final_transcript", "answer_extracted", "answer_extracted", "progress", "pdf_updated", "done",
        ]
        assert batch_values(events) == {"a3_alcohol": "Y", "a2_tobacco": "daily"}
        assert of(events, "progress")[0]["remaining"] == 0
        done, = of(events, "done")
        assert done["pdf_already_updated"] is True and done["issues"] == []
        assert done["answers"]["a3_alcohol"] == "Y" and done["answers"]["a2_tobacco"] == "daily"
    with client.websocket_connect(url) as ws:
        restored = read_until(ws, {"done"}, [])
        assert restored["answers"] == done["answers"] and "pdf_already_updated" not in restored


def test_sex_event_names_b2_values_and_metadata_cleared_from_older_record(client):  # noqa: F811
    rid, _, url = open_session(client)
    answers = full_female_answers(b2_breast_lump="Y")
    del answers["sex"], answers["name"]
    seed_answers(rid, answers)
    with client.websocket_connect(url) as ws:
        read_until(ws, {"question"}, [])
        events = say(ws, "My name is Kavita Pawar, male")
    assert turn_event_types(events) == [
        "final_transcript", "answer_extracted", "answer_extracted", "progress", "pdf_updated", "question",
    ]
    sex = next(event for event in of(events, "answer_extracted") if event["field_id"] == "sex")
    cleared = {field["id"] for field in load_form()["fields"] if field["section"] == "B2"}
    assert set(sex["cleared_fields"]) == cleared and sex["score"]["symptom_yes"] == []
    stored_answers, meta, _, _, _ = record_snapshot(rid)
    assert not (cleared & stored_answers.keys()) and not (cleared & meta.keys())
