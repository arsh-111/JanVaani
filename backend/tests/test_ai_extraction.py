"""Approach 3: rules first; the small AI only cleans free-text answers that still look like a sentence, in the
background, and only words really present in the transcript are accepted."""
import asyncio
import json
import time

import httpx
import pytest
from sqlalchemy import select

from app import extraction as ex
from app.providers.base import LLMProvider

from .test_integration import client, events_until_pong, login, read_until, turn_event_types  # noqa: F401
from .test_manual_mode import say


# ------------------------------------------------------------------ rules (no AI), from real transcripts
@pytest.mark.parametrize("fid,heard,value,ai", [
    ("name", "my name is abhi", "Abhi", False),
    ("name", "Mazha poorn naav Harshal Shivaji Shirke.", "Harshal Shivaji Shirke", False),
    ("name", "माझं पूर्ण नाव Harshal आहे, Harshal Shivaji Shirke.", "Harshal Shivaji Shirke", False),
    ("name", "माय नेम इज अभी", "अभी", False),
    ("name", "मेरा नाम अभी है जी", "अभी", False),
    ("name", "हां जी, मेरा नाम सुनीता पाटील है, सुनीता", "सुनीता पाटील", False),
    ("name", "Achha karke diya hai waise usne.", None, True),  # chit-chat: kept only until the AI checks it
    ("village", "my village is Shivapur", "Shivapur", False),
    ("village", "माझं गाव शिवापूर आहे", "शिवापूर", False),
    ("address", "Kirloskarwadi, Sangli taluka Palus.", "Kirloskarwadi Sangli taluka Palus", False),
    ("address", "I live in Shivapur near the temple", "Shivapur near the temple", False),
    ("phc", "we go to the Palus PHC", None, True),
])
def test_rules_strip_lead_ins_and_flag_what_still_looks_like_a_sentence(fid, heard, value, ai):
    r = ex.extract(fid, heard)
    assert r.status == "ok"
    if value is not None:
        assert r.value == value
    assert ex.needs_ai(fid, r) is ai


@pytest.mark.parametrize("heard", ["माहीत नाही.", "मला माहीत नाही", "पता नहीं", "I don't know", "mahit nahi"])
def test_dont_know_is_never_stored_as_a_name_or_place(heard):
    assert ex.extract("mpw_anm_name", heard).status == "skipped"
    assert ex.extract("village", heard).status == "skipped"


def test_a_question_is_not_an_address():
    assert ex.extract("address", "तुमचा पत्ता काय?").status == "none"
    assert ex.extract("village", "What is your village?").status == "none"


def test_structured_answers_never_go_to_the_ai():
    for fid, heard in [("age", "I am 42 years old"), ("telephone", "my number is 98765 43210"), ("sex", "I am a woman")]:
        assert not ex.needs_ai(fid, ex.extract(fid, heard))


def test_verify_span_accepts_only_words_from_the_transcript():
    heard = "Okay so we live in house 12, near the Maruti temple, Shivapur."
    assert ex.verify_span("house 12, near the Maruti temple, Shivapur", heard) == "house 12 near the Maruti temple Shivapur"
    assert ex.verify_span("HOUSE 12 near the maruti temple", heard) == "house 12 near the Maruti temple"  # case kept
    assert ex.verify_span("Shivapur village", heard) is None  # "village" was never said
    assert ex.verify_span("Shivapura", heard) is None  # a changed word
    assert ex.verify_span("", heard) is None
    assert ex.verify_span("हर्षल", "माझं नाव हर्षल आहे") == "हर्षल"
    assert ex.verify_span("शिवापूर", "आम्ही शिवापूरला राहतो") == "शिवापूर"  # Marathi case ending dropped
    assert ex.verify_span("शिवा", "आम्ही शिवापूरला राहतो") is None  # but not any shorter piece


# ------------------------------------------------------------------ the interview, with a fake AI
class FakeAI(LLMProvider):
    name = "fake"

    def __init__(self, reply=None, delay=0.0, *, hold_reply=False):
        self.reply, self.delay, self.calls = reply, delay, []
        self.reply_ready = asyncio.Event() if hold_reply else None

    async def extract(self, field, text, lang):
        return None

    async def extract_span(self, field, text, lang):
        self.calls.append((field["id"], text))
        if self.reply_ready is not None:
            await self.reply_ready.wait()
        if self.delay:
            await asyncio.sleep(self.delay)
        return self.reply


def _interview(client, monkeypatch, ai, utterance, field="name", timeout=None, *, following_utterance=None):  # noqa: F811
    from app import providers
    from app.config import settings as cfg
    monkeypatch.setattr(providers, "make_llm", lambda: ai)
    if timeout is not None:
        monkeypatch.setattr(cfg, "ai_refine_timeout_s", timeout)
    token = login(client)
    rid = client.post("/api/sessions", json={"lang": "en"}, headers={"Authorization": f"Bearer {token}"}).json()["record_id"]
    with client.websocket_connect(f"/ws/session/{rid}?token={token}&lang=en&conv=en&mode=auto") as ws:
        read_until(ws, {"question"}, [])
        ws.send_text(json.dumps({"type": "goto", "field_id": field}))
        read_until(ws, {"question"}, [])
        seen = say(ws, utterance)
        first = next(e for e in seen if e["type"] in {"answer_extracted", "validation_failed", "progress"})
        if following_utterance is not None:
            following = say(ws, following_utterance)
            assert turn_event_types(following) == ["final_transcript"]
        if ai.reply_ready is not None:
            ws.portal.call(ai.reply_ready.set)
        time.sleep(0.4 if timeout is None else timeout + 0.4)  # let the background clean-up finish
        seen.extend(events_until_pong(ws))
    from app.db import Record, get_db

    with get_db() as db:
        rec = db.get(Record, rid)
        return first, seen, dict(rec.answers or {}), dict(rec.field_meta or {})


def test_messy_answer_is_shown_at_once_then_replaced_by_the_cleaned_one(client, monkeypatch):  # noqa: F811
    from app.db import ExtractedAnswer, get_db

    ai = FakeAI({"status": "answer", "value": "Kavita Pawar"}, hold_reply=True)
    text = "Achha ji listen, my name is Kavita Pawar okay"
    first, seen, answers, meta = _interview(client, monkeypatch, ai, text, following_utterance="Okay")
    assert turn_event_types(seen) == [
        "final_transcript", "answer_extracted", "progress", "pdf_updated", "question",
        "answer_refined", "progress", "pdf_updated",
    ]
    assert first["field_id"] == "name" and first["badge"] == "amber" and first["method"] == "rule"
    assert first["transcript"] == text and first["value"] == "Achha Listen Kavita Pawar"
    refined = next(e for e in seen if e["type"] == "answer_refined")
    assert refined["field_id"] == "name"
    assert refined["value"] == "Kavita Pawar" and refined["badge"] == "green" and refined["method"] == "ai"
    assert refined["previous"] == first["value"] and refined["labels"] == first["labels"]
    assert refined["displays"] == {lang: "Kavita Pawar" for lang in first["displays"]}
    assert answers["name"] == "Kavita Pawar" and meta["name"]["method"] == "ai" and meta["name"]["ai"] == "cleaned"
    assert meta["name"]["transcript"] == text
    assert ai.calls == [("name", text)]
    transcript_id = next(e["transcript_id"] for e in seen if e["type"] == "final_transcript")
    with get_db() as db:
        rows = db.scalars(select(ExtractedAnswer).where(ExtractedAnswer.transcript_id == transcript_id)
                          .order_by(ExtractedAnswer.id)).all()
        assert [(row.field_id, row.method, row.value) for row in rows] == [
            ("name", "rule", first["value"]), ("name", "ai", "Kavita Pawar"),
        ]


def test_clean_answers_never_call_the_ai(client, monkeypatch):  # noqa: F811
    ai = FakeAI({"status": "answer", "value": "x"})
    first, seen, answers, _ = _interview(client, monkeypatch, ai, "My name is Kavita Pawar")
    assert turn_event_types(seen) == ["final_transcript", "answer_extracted", "progress", "pdf_updated", "question"]
    transcript = next(e for e in seen if e["type"] == "final_transcript")
    assert transcript["speaker"] == "family" and transcript["mapped_to"] == "name"
    assert next(e for e in seen if e["type"] == "question")["field_id"] == "identifier"
    assert first["field_id"] == "name" and first["badge"] == "green" and first["method"] == "rule"
    assert first["value"] == answers["name"] == "Kavita Pawar"
    assert ai.calls == []


def test_an_invented_answer_is_refused(client, monkeypatch):  # noqa: F811
    ai = FakeAI({"status": "answer", "value": "Kavita Patil"})  # "Patil" was never said
    _, seen, answers, meta = _interview(client, monkeypatch, ai, "Achha ji listen, my name is Kavita Pawar okay")
    assert not any(e["type"] == "answer_refined" for e in seen)
    assert meta["name"]["ai"] == "rejected" and meta["name"]["confidence"] < 0.8  # stays amber for the ASHA
    assert "Patil" not in answers["name"]


def test_a_slow_ai_keeps_the_rule_value(client, monkeypatch):  # noqa: F811
    ai = FakeAI({"status": "answer", "value": "Kavita Pawar"}, delay=1.0)
    first, seen, _, meta = _interview(client, monkeypatch, ai, "Achha ji listen, my name is Kavita Pawar okay", timeout=0.2)
    assert first["type"] == "answer_extracted"
    assert not any(e["type"] == "answer_refined" for e in seen)
    assert meta["name"]["ai"] == "unavailable" and meta["name"]["confidence"] < 0.8


def test_small_talk_stays_amber_for_the_asha(client, monkeypatch):  # noqa: F811
    ai = FakeAI({"status": "no_answer", "value": ""})
    _, seen, _, meta = _interview(client, monkeypatch, ai, "Achha karke diya hai waise usne")
    assert meta["name"]["ai"] == "not_an_answer" and meta["name"]["confidence"] < 0.8


def test_dont_know_for_a_required_field_goes_to_review_not_into_the_form(client, monkeypatch):  # noqa: F811
    ai = FakeAI()
    _, seen, answers, meta = _interview(client, monkeypatch, ai, "माहीत नाही")
    assert not answers.get("name") and meta["name"]["status"] == "needs_review"
    assert ai.calls == []


# ------------------------------------------------------------------ the Groq adapter (HTTP mocked)
def _groq(handler):
    from app.providers.groq import GroqLLM
    g = GroqLLM("test-key", "openai/gpt-oss-20b")
    g.client = httpx.AsyncClient(base_url="https://api.groq.com/openai/v1", transport=httpx.MockTransport(handler))
    return g


def _reply(content):
    return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(content)}}]})


def test_groq_request_is_small_strict_and_fast():
    from app.forms import load_form
    bodies = []

    def handler(req):
        bodies.append(json.loads(req.content))
        return _reply({"status": "answer", "value": "Harshal Shivaji Shirke"})

    out = asyncio.run(_groq(handler).extract_span(load_form()["by_id"]["name"], "Mazha poorn naav Harshal Shivaji Shirke", "mr"))
    assert out == {"status": "answer", "value": "Harshal Shivaji Shirke"}
    b = bodies[0]
    assert b["model"] == "openai/gpt-oss-20b" and b["temperature"] == 0
    assert b["reasoning_effort"] == "low" and b["include_reasoning"] is False
    assert b["response_format"]["type"] == "json_schema" and b["response_format"]["json_schema"]["strict"] is True
    assert "Mazha poorn naav" in b["messages"][-1]["content"]


def test_groq_falls_back_to_json_mode_and_survives_errors():
    from app.forms import load_form
    field = load_form()["by_id"]["village"]
    calls = []

    def schema_rejected(req):
        calls.append(json.loads(req.content)["response_format"]["type"])
        if calls[-1] == "json_schema":
            return httpx.Response(400, json={"error": {"message": "response_format json_schema not supported"}})
        return _reply({"status": "answer", "value": "Shivapur"})

    assert asyncio.run(_groq(schema_rejected).extract_span(field, "my village is Shivapur", "en"))["value"] == "Shivapur"
    assert calls == ["json_schema", "json_object"]
    assert asyncio.run(_groq(lambda r: httpx.Response(429, json={})).extract_span(field, "x", "en")) is None
    assert asyncio.run(_groq(lambda r: httpx.Response(200, json={"choices": [{"message": {"content": "not json"}}]}))
                       .extract_span(field, "x", "en")) is None
