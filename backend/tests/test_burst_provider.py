"""Strict Groq transport and bounded, evidence-checked session fallback."""

import asyncio
import json

import httpx
import pytest

from app.burst import BurstSpan
from app.forms import load_form
from app.providers.base import LLMProvider
from app.providers.groq import GROQ_URL, GroqLLM

from .test_burst_session import batch_values, open_session, record_snapshot
from .test_integration import client, events_until_pong, read_until, turn_event_types  # noqa: F401
from .test_manual_mode import of, say

MESSY = "My name is Kavita Pawar listen, age 52, female"
GOOD_SPAN = BurstSpan("name", "Kavita Pawar")


def completion(content):
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


async def mocked_groq(handler):
    llm = GroqLLM("test-key", "openai/gpt-oss-20b")
    await llm.client.aclose()
    llm.client = httpx.AsyncClient(base_url=GROQ_URL, transport=httpx.MockTransport(handler))
    return llm


def call_groq(handler, fields=("name",)):
    async def run():
        llm = await mocked_groq(handler)
        form = load_form()["by_id"]
        async with llm.client:
            return await llm.extract_burst([form[fid] for fid in fields], MESSY, "en")

    return asyncio.run(run())


def test_groq_requests_one_strict_schema_with_only_offered_ids():
    requests = []

    def handler(request):
        assert request.method == "POST" and request.url.path == "/openai/v1/chat/completions"
        requests.append(json.loads(request.content))
        return completion('{"items":[{"field_id":"name","text":"Kavita Pawar"}]}')

    assert call_groq(handler, ("name", "address")) == [GOOD_SPAN]
    body, = requests
    assert body["temperature"] == 0
    response_format = body["response_format"]
    assert response_format["type"] == "json_schema"
    spec = response_format["json_schema"]
    assert spec["strict"] is True
    schema = spec["schema"]
    assert schema["type"] == "object" and schema["required"] == ["items"] and schema["additionalProperties"] is False
    array = schema["properties"]["items"]
    assert array["type"] == "array"
    assert array["items"] == {
        "type": "object",
        "properties": {"field_id": {"type": "string", "enum": ["name", "address"]}, "text": {"type": "string"}},
        "required": ["field_id", "text"],
        "additionalProperties": False,
    }
    prompt = json.loads(body["messages"][-1]["content"])
    assert prompt["answer_transcript"] == MESSY and prompt["spoken_language"] == "en"
    assert [q["field_id"] for q in prompt["questions"]] == ["name", "address"]


def test_groq_discards_unsupported_ids_and_preserves_duplicates_for_rejection():
    def handler(_):
        return completion('{"items":[{"field_id":"age","text":"52"},{"field_id":"name","text":"Kavita Pawar"},'
                          '{"field_id":"name","text":"Kavita"}]}')

    assert call_groq(handler) == [GOOD_SPAN, BurstSpan("name", "Kavita")]


def test_strict_rejection_skips_burst_json_fallback_and_single_field_can_use_json_mode():
    requested = []

    def handler(request):
        requested.append(json.loads(request.content)["response_format"]["type"])
        if requested[-1] == "json_schema":
            return httpx.Response(400, json={"error": {"message": "response_format json_schema not supported"}})
        return completion('{"status":"answer","value":"Kavita Pawar"}')

    async def run():
        llm = await mocked_groq(handler)
        name = load_form()["by_id"]["name"]
        async with llm.client:
            assert await llm.extract_burst([name], MESSY, "en") is None
            assert requested == ["json_schema"]
            assert await llm.extract_burst([name], MESSY, "en") is None
            assert requested == ["json_schema"]
            assert await llm.extract_span(name, MESSY, "en") == {"status": "answer", "value": "Kavita Pawar"}

    asyncio.run(run())
    assert requested == ["json_schema", "json_object"]


@pytest.mark.parametrize("content", [
    "not json",
    '{"items":[{"field_id":"name"}]}',
    '{"items":[{"field_id":"name","text":52}]}',
    '{"items":[{"field_id":"name","text":"Kavita Pawar","confidence":1}]}',
    '{"items":[],"answer":"Kavita Pawar"}',
])
def test_groq_rejects_malformed_or_non_schema_replies(content):
    assert call_groq(lambda _: completion(content)) is None


@pytest.mark.parametrize("response", [
    pytest.param(lambda: httpx.Response(429, json={"error": "rate limited"}), id="rate-limit"),
    pytest.param(lambda: httpx.Response(200, json={"choices": []}), id="invalid-envelope"),
    pytest.param(lambda: httpx.Response(200, content=b"bad response"), id="invalid-http-json"),
])
def test_groq_request_errors_return_none_without_retry(response):
    requests = []

    def handler(request):
        requests.append(request)
        return response()

    assert call_groq(handler) is None
    assert len(requests) == 1


class BurstAI(LLMProvider):
    def __init__(self, reply=None, *, hold=False):
        self.reply = reply
        self.calls = []
        self.single_calls = []
        self.started = asyncio.Event()
        self.release = asyncio.Event() if hold else None
        self.cancelled = False

    async def extract(self, field, text, lang):
        self.single_calls.append(("extract", field["id"]))
        return None

    async def extract_span(self, field, text, lang):
        self.single_calls.append(("extract_span", field["id"]))
        return None

    async def extract_burst(self, candidate_fields, text, lang):
        self.calls.append(([field["id"] for field in candidate_fields], text, lang))
        self.started.set()
        if self.release is not None:
            try:
                await self.release.wait()
            except asyncio.CancelledError:
                self.cancelled = True
                raise
        return self.reply


def install_fake(monkeypatch, ai, *, timeout=None):
    from app import providers
    from app.config import settings

    monkeypatch.setattr(providers, "make_llm", lambda: ai)
    if timeout is not None:
        monkeypatch.setattr(settings, "ai_refine_timeout_s", timeout)


def send_burst(client, text):  # noqa: F811
    rid, _, url = open_session(client)
    with client.websocket_connect(url) as ws:
        read_until(ws, {"question"}, [])
        return rid, say(ws, text)


def test_verified_span_joins_rule_siblings_in_one_commit(client, monkeypatch):  # noqa: F811
    ai = BurstAI([GOOD_SPAN])
    install_fake(monkeypatch, ai)
    rid, events = send_burst(client, MESSY)
    assert turn_event_types(events) == [
        "final_transcript", "answer_extracted", "answer_extracted", "answer_extracted", "progress", "pdf_updated", "question",
    ]
    assert ai.calls == [(["name"], MESSY, "en")] and ai.single_calls == []
    assert batch_values(events) == {"name": "Kavita Pawar", "age": 52, "sex": "F"}
    transcript, = of(events, "final_transcript")
    assert transcript["mapped_fields"] == ["name", "age", "sex"] and transcript["text"] == MESSY
    answer, *siblings = of(events, "answer_extracted")
    assert answer["method"] == "ai" and answer["badge"] == "green"
    assert answer["transcript"] == "My name is Kavita Pawar listen"
    assert all(event["method"] == "rule" for event in siblings)
    _, meta, state, transcripts, rows = record_snapshot(rid)
    assert state["pointer"] == "identifier" and meta["name"]["method"] == "ai"
    assert [t.id for t in transcripts] == [transcript["transcript_id"]]
    assert [(row.field_id, row.method, row.transcript_id) for row in rows] == [
        (event["field_id"], event["method"], transcript["transcript_id"]) for event in [answer, *siblings]
    ]


def assert_rule_siblings(events):
    assert turn_event_types(events) == [
        "final_transcript", "answer_extracted", "answer_extracted", "progress", "pdf_updated", "validation_failed", "reask",
    ]
    assert batch_values(events) == {"age": 52, "sex": "F"}
    assert of(events, "final_transcript")[0]["mapped_fields"] == ["age", "sex"]
    assert of(events, "reask")[0]["field_id"] == "name"
    assert all(event["method"] == "rule" for event in of(events, "answer_extracted"))


@pytest.mark.parametrize("reply", [
    None,
    [BurstSpan("name", "Kavita Patil")],
    [BurstSpan("name", "female")],
    [BurstSpan("name", "My name")],
    [BurstSpan("sex", "female")],
    [GOOD_SPAN, GOOD_SPAN],
    [GOOD_SPAN, BurstSpan("name", "Kavita")],
])
def test_rejected_spans_leave_rule_siblings_available(client, monkeypatch, reply):  # noqa: F811
    ai = BurstAI(reply)
    install_fake(monkeypatch, ai)
    _, events = send_burst(client, MESSY)
    assert_rule_siblings(events)
    assert ai.calls == [(["name"], MESSY, "en")] and ai.single_calls == []


def test_provider_timeout_cancels_the_call_and_commits_rule_siblings(client, monkeypatch):  # noqa: F811
    ai = BurstAI([GOOD_SPAN], hold=True)
    install_fake(monkeypatch, ai, timeout=0.03)
    _, events = send_burst(client, MESSY)
    assert_rule_siblings(events)
    assert ai.cancelled and ai.calls == [(["name"], MESSY, "en")] and ai.single_calls == []


@pytest.mark.parametrize("text,accepted", [
    ("My name is Kavita Pawar, age 52, female", {"name": "Kavita Pawar", "age": 52, "sex": "F"}),
    (f"[noisy] {MESSY}", {}),
    ("Age 52, I have a cough, I drink alcohol", {"age": 52}),
    ("Age 52 or 54, female", {"sex": "F"}),
])
def test_provider_is_not_called_for_clean_low_confidence_or_unsupported_bursts(client, monkeypatch, text, accepted):  # noqa: F811
    ai = BurstAI([GOOD_SPAN])
    install_fake(monkeypatch, ai)
    _, events = send_burst(client, text)
    assert of(events, "final_transcript")[0]["burst"] is True
    assert batch_values(events) == accepted
    assert ai.calls == [] and ai.single_calls == []


async def wait_for_call(ai):
    await asyncio.wait_for(ai.started.wait(), timeout=5)


def start_live_burst(ws, rid, ai):
    from app.main import SESSIONS

    # Real streaming STT invokes on_stt from its reader task while the WebSocket still handles controls.
    future = ws.portal.start_task_soon(SESSIONS[rid].on_stt, {
        "kind": "final", "text": MESSY, "confidence": 0.96, "provider": "mock",
    })
    try:
        ws.portal.call(wait_for_call, ai)
    except BaseException:
        future.cancel()
        raise
    return future


@pytest.mark.parametrize("messages,expected_types,pointer,phase", [
    ([{"type": "pause"}], ["paused"], "name", "asking"),
    ([{"type": "pause"}, {"type": "unpause"}], ["paused", "unpaused", "question"], "name", "asking"),
    ([{"type": "goto", "field_id": "identifier"}], ["question"], "identifier", "asking"),
    ([{"type": "goto", "field_id": "identifier"}, {"type": "goto", "field_id": "name"}],
     ["question", "question"], "name", "asking"),
    ([{"type": "skip", "field_id": "name"}], ["progress", "question"], "identifier", "asking"),
    ([{"type": "finish", "force": True}], ["progress", "done"], None, "review"),
])
def test_provider_result_is_discarded_when_interview_controls_move_on(client, monkeypatch, messages, expected_types,
                                                                     pointer, phase):  # noqa: F811
    ai = BurstAI([GOOD_SPAN], hold=True)
    install_fake(monkeypatch, ai, timeout=10)
    rid, _, url = open_session(client)
    with client.websocket_connect(url) as ws:
        read_until(ws, {"question"}, [])
        pending = start_live_burst(ws, rid, ai)
        try:
            for message in messages:
                ws.send_json(message)
            assert turn_event_types(events_until_pong(ws)) == expected_types
        finally:
            ws.portal.call(ai.release.set)
            pending.result(timeout=5)
        assert events_until_pong(ws) == []
    answers, _, state, transcripts, rows = record_snapshot(rid)
    assert state["pointer"] == pointer and state["phase"] == phase
    assert not ({"name", "age", "sex"} & answers.keys())
    assert not transcripts and not rows
    assert ai.calls == [(["name"], MESSY, "en")] and not ai.cancelled


@pytest.mark.parametrize("edited,value,accepted", [
    ("name", "Worker Edit", {"age": 52, "sex": "F"}),
    ("age", 48, {"name": "Kavita Pawar", "sex": "F"}),
])
def test_live_worker_edit_is_preserved_and_remaining_fields_are_revalidated(client, monkeypatch, edited, value,
                                                                           accepted):  # noqa: F811
    ai = BurstAI([GOOD_SPAN], hold=True)
    install_fake(monkeypatch, ai, timeout=10)
    rid, headers, url = open_session(client)
    with client.websocket_connect(url) as ws:
        read_until(ws, {"question"}, [])
        pending = start_live_burst(ws, rid, ai)
        try:
            response = client.patch(f"/api/records/{rid}", headers=headers, json={"answers": {edited: value}})
            assert response.status_code == 200 and response.json()["patch_errors"] == []
        finally:
            ws.portal.call(ai.release.set)
            pending.result(timeout=5)
        events = events_until_pong(ws)
    assert turn_event_types(events) == [
        "final_transcript", "answer_extracted", "answer_extracted", "progress", "pdf_updated", "question",
    ]
    assert batch_values(events) == accepted
    assert of(events, "final_transcript")[0]["mapped_fields"] == list(accepted)
    answers, meta, _, _, rows = record_snapshot(rid)
    assert answers[edited] == value and meta[edited]["status"] == "edited"
    assert edited not in {row.field_id for row in rows}
    assert ai.calls == [(["name"], MESSY, "en")] and not ai.cancelled
