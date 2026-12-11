"""Browser-extension forms: rules first, a verified AI step, and the authenticated API."""
import asyncio
import io
import wave

import pytest

from app import webform
from app.providers.base import LLMProvider
from app.providers.mock import MockLLM

from .test_integration import client, login  # noqa: F401  (fixture re-use)

FIELDS = [
    {"id": "f0", "label": "Full name", "type": "text", "required": True},
    {"id": "f1", "label": "Email address", "type": "email"},
    {"id": "f2", "label": "Phone", "type": "tel"},
    {"id": "f3", "label": "Years of experience", "type": "number", "min": 0, "max": 60},
    {"id": "f4", "label": "Gender", "type": "radio", "options": ["Male", "Female", "Other"]},
    {"id": "f5", "label": "Why do you want to work with us?", "type": "textarea"},
]


class FakeLLM(LLMProvider):
    def __init__(self, items):
        self.items = items
        self.seen = None

    async def extract(self, field, text, lang):
        return None

    async def extract_webform(self, fields, text, lang):
        self.seen = fields
        return self.items


def run(transcript, items=None, fields=FIELDS):
    form = webform.WebFormIn(fields=fields, transcript=transcript)
    llm = MockLLM() if items is None else FakeLLM(items)
    return asyncio.run(webform.extract_form(form, llm))


def values(out):
    return {r["field_id"]: r["value"] for r in out["results"] if r["field_id"]}


SPOKEN = ("My email is priya dot shah at the rate gmail dot com. I have 6 years of experience. "
          "My full name is Priya Shah. My phone number is 98765 43210. I am female.")


def test_rules_map_several_answers_in_any_order_without_ai():
    out = run(SPOKEN)
    assert values(out) == {"f0": "Priya Shah", "f1": "priya.shah@gmail.com", "f2": "9876543210", "f3": "6",
                           "f4": "Female"}
    assert out["unresolved"] == ["f5"] and out["ai"] is False
    assert all(r["evidence"] in SPOKEN and r["method"] == "rule" for r in out["results"])


def test_ai_narrative_is_lightly_refined_but_never_invented():
    said = ("I want to work with you because um because I love building tools for for health workers. "
            "I am female.")
    out = run(said, [
        {"field_id": "f5", "value": "I love building tools for health workers.",
         "evidence": "because I love building tools for for health workers"},
        {"field_id": "f0", "value": "Priya Shah", "evidence": "Priya Shah"},  # not in the transcript
    ])
    assert values(out) == {"f5": "I love building tools for health workers.", "f4": "Female"}


def test_ai_answer_with_new_facts_is_refused():
    said = "I want to work with you because I love building tools."
    out = run(said, [{"field_id": "f5", "value": "I love building award-winning tools at Google.",
                      "evidence": "because I love building tools"}])
    assert "f5" not in values(out)


def test_choice_must_be_one_of_the_page_options_and_duplicates_are_dropped():
    said = "मी स्त्री आहे. Five years experience."
    out = run(said, [
        {"field_id": "f4", "value": "Woman", "evidence": "मी स्त्री आहे"},
        {"field_id": "f3", "value": "5", "evidence": "Five years experience"},
        {"field_id": "f3", "value": "5", "evidence": "Five years experience"},
    ])
    assert values(out) == {"f3": "5"}  # Woman is not an option; the AI's f3, given twice, is dropped: rules see the 5
    out = run(said, [{"field_id": "f4", "value": "Female", "evidence": "मी स्त्री आहे"}])
    assert values(out) == {"f4": "Female", "f3": "5"}


def test_marathi_answers_stay_in_the_speakers_script():
    said = "माझं नाव प्रिया शहा आहे. माझा फोन नंबर ९८७६५४३२१० आहे."
    out = run(said, [{"field_id": "f0", "value": "प्रिया शहा", "evidence": "प्रिया शहा"}])
    assert values(out) == {"f0": "प्रिया शहा", "f2": "9876543210"}
    translated = run(said, [{"field_id": "f0", "value": "Priya Shah", "evidence": "प्रिया शहा"}])
    assert "f0" not in values(translated)


def test_hindi_code_mixed_number_and_email():
    said = "मेरा experience पांच years है. Email है ravi at the rate example dot com."
    out = run(said, [{"field_id": "f3", "value": "5", "evidence": "मेरा experience पांच years है"}])
    assert values(out) == {"f1": "ravi@example.com", "f3": "5"}


def test_conflicting_answers_are_left_unresolved():
    fields = [{"id": "f0", "label": "Age", "type": "number"}]
    out = run("My age is 30. My age is 32.", fields=fields)  # no correction cue: which one is meant?
    assert out["results"] == [] and out["ambiguous"] == ["f0"]
    out = run("My age is 30.", [{"field_id": "f0", "value": "31", "evidence": "My age is 30"}], fields=fields)
    assert values(out) == {"f0": "30"}  # the AI's 31 is not in the evidence: the rule value stands


def test_rules_and_ai_disagreeing_on_a_structured_answer_is_ambiguous():
    fields = [{"id": "f0", "label": "Gender", "type": "radio", "options": ["Male", "Female"]}]
    out = run("I am female, he is male", [{"field_id": "f0", "value": "Male", "evidence": "he is male"}],
              fields=fields)
    assert out["results"] == []


def test_dont_know_out_of_range_and_maxlength():
    fields = [{"id": "f0", "label": "Notice period in days", "type": "number", "max": 90},
              {"id": "f1", "label": "Current city", "type": "text", "maxlength": 5}]
    out = run("Notice period is 120 days. I don't know my current city. Current city is Pune Maharashtra.",
              fields=fields)
    assert values(out) == {}


def test_date_and_checkbox_and_select():
    fields = [{"id": "f0", "label": "Date of birth", "type": "date"},
              {"id": "f1", "label": "I am willing to relocate", "type": "checkbox"},
              {"id": "f2", "label": "Highest degree", "type": "select", "options": ["Bachelor's", "Master's", "PhD"]}]
    said = "Date of birth 7 March 1990. Yes I am willing to relocate. My highest degree is PhD."
    assert values(run(said, fields=fields)) == {"f0": "1990-03-07", "f1": True, "f2": "PhD"}


def test_page_text_is_sent_as_data_only():
    llm = FakeLLM([])
    form = webform.WebFormIn(fields=FIELDS[:1], transcript="hello")
    asyncio.run(webform.extract_form(form, llm))
    assert llm.seen == [{"field_id": "f0", "question": "Full name", "type": "text"}]


def test_wav_is_cut_into_pieces_sarvam_accepts():
    from app.providers.sarvam import _wav_chunks

    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
        w.writeframes(b"\0\0" * 16000 * 60)
    chunks = _wav_chunks(buf.getvalue(), 25)
    assert len(chunks) == 3 and all(c.startswith(b"RIFF") for c in chunks)


def test_api_requires_login_validates_and_extracts(client):  # noqa: F811
    body = {"fields": FIELDS, "transcript": SPOKEN}
    assert client.post("/api/webform/extract", json=body).status_code == 401
    auth = {"Authorization": f"Bearer {login(client)}"}
    assert client.post("/api/webform/extract", json={**body, "fields": [{"id": "x", "label": "a", "type": "text"}]},
                       headers=auth).status_code == 422
    r = client.post("/api/webform/extract", json=body, headers=auth)
    assert r.status_code == 200 and len(r.json()["results"]) == 5
    # mock mode has no server speech recognition: the extension falls back to the browser's
    r = client.post("/api/webform/transcribe", content=b"RIFF....", headers={**auth, "Content-Type": "audio/wav"})
    assert r.status_code == 503 and r.json()["detail"]["code"] == "stt_unavailable"


def _clip(seconds: float) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
        w.writeframes(b"\0\0" * int(16000 * seconds))
    return buf.getvalue()


def test_transcribe_daily_limit(client, monkeypatch):  # noqa: F811
    """Each user may send so many seconds a day to Sarvam (billed per second, rounded up); then the extension is told
    to use browser speech (503). Bad audio is refused before anything is sent."""
    from app import main
    from app.providers import sarvam

    calls = []

    async def fake(key, wav, lang):
        calls.append(len(wav))
        return "my name is ramesh"
    monkeypatch.setattr(main.providers, "stt_status", lambda: {"active": "sarvam"})
    monkeypatch.setattr(sarvam, "transcribe_wav", fake)
    monkeypatch.setattr(main.settings, "webform_stt_daily_seconds", 5)
    auth = {"Authorization": f"Bearer {login(client)}", "Content-Type": "audio/wav"}
    post = lambda body: client.post("/api/webform/transcribe", content=body, headers=auth)  # noqa: E731

    assert post(b"RIFF....").status_code == 400  # not a readable WAV: never sent
    assert post(_clip(2.2)).json() == {"transcript": "my name is ramesh"}  # 3 s used (rounded up)
    assert post(_clip(2)).status_code == 200  # 5 s used
    r = post(_clip(0.5))
    assert r.status_code == 503 and r.json()["detail"]["code"] == "stt_quota"
    assert len(calls) == 2


def test_extension_clips_use_saaras_v4(monkeypatch):
    """The extension's clips go to saaras:v4 in the live interview's mode (saarika:v2.5 is retired)."""
    import httpx
    from app.providers import sarvam

    sent = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request.content)
        return httpx.Response(200, json={"transcript": "नमस्कार"})

    real = httpx.AsyncClient
    monkeypatch.setattr(sarvam.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.delenv("SARVAM_BATCH_STT_MODEL", raising=False)
    monkeypatch.delenv("SARVAM_STT_MODE", raising=False)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000), w.writeframes(b"\0\0" * 16000)
    assert asyncio.run(sarvam.transcribe_wav("key", buf.getvalue(), "mr")) == "नमस्कार"
    assert b'name="model"\r\n\r\nsaaras:v4' in sent[0] and b'name="mode"\r\n\r\ncodemix' in sent[0]


def test_long_dropdowns_are_accepted():
    """A country (~250) or district (~780) list must not make the whole request fail (the extension used to say
    "Can't reach the JanVaani server")."""
    countries = [f"Country {i}" for i in range(250)]
    form = webform.WebFormIn(fields=[{"id": "f0", "label": "Country", "type": "select", "options": countries}],
                             transcript="I live in Country 7")
    assert len(form.fields[0].options) == 250
    with pytest.raises(ValueError):
        webform.WebFormIn(fields=[{"id": "f0", "label": "C", "type": "select", "options": ["x"] * 1001}], transcript="x")


def test_lever_style_text_fields():
    """Lever's Phone box is type=text: "number is ..." must not be typed into it. Location keeps the place only."""
    fields = [{"id": "f0", "label": "Phone", "type": "text"}, {"id": "f1", "label": "Current location", "type": "text"},
              {"id": "f2", "label": "Website", "type": "url"}]
    out = values(run("my phone number is 8208291518. my current location is Pune.", [], fields))
    assert out == {"f0": "8208291518", "f1": "Pune"}


def test_spoken_email_split_into_words_and_gmail_co():
    """Speech splits a joined name ("priyashah111" -> "priya shah 111") and drops the m of "com"."""
    from app import extraction
    said = {"my email id is priya shah 111 at the gmail dot co": "priyashah111@gmail.com",
            "मेरा ईमेल priya shah at gmail dot com है": "priyashah@gmail.com",
            "my email is p.shah at yahoo dot co dot in": "p.shah@yahoo.co.in"}
    assert {s: extraction._email(s).value for s in said} == said
    fields = [{"id": "f0", "label": "Email", "type": "email"}, {"id": "f1", "label": "Full name", "type": "text"}]
    assert values(run("My name is Priya Shah. My email is priya shah 111 at gmail dot com.", [], fields)) == {
        "f0": "priyashah111@gmail.com", "f1": "Priya Shah"}
