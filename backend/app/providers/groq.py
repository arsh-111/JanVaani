"""Small, fast AI extractor on Groq (OpenAI-compatible chat API, default model openai/gpt-oss-20b).

It never hears audio and never speaks: it receives one question plus the transcript Sarvam produced and returns
only the answer, copied from the transcript. The server then checks that the words really are in the transcript
(extraction.verify_span), so a made-up answer is refused. Used only when the rules' result still looks like a
sentence; everything else stays rule-based. Any failure (no key, timeout, rate limit, bad JSON) returns None and the
rule result is kept, marked for the ASHA to check.
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any

import httpx
from pydantic import BaseModel, ValidationError

from .base import LLMProvider
from .llm import SYSTEM as VALUE_SYSTEM, LLMAnswer, value_schema

log = logging.getLogger("janwani.groq")

GROQ_URL = "https://api.groq.com/openai/v1"

SPAN_SYSTEM = (
    "You extract the answer to ONE survey question from a speech transcript. The speech is Marathi, Hindi or "
    "English, often mixed: English words may be written in Devanagari and Marathi/Hindi words in Latin letters.\n"
    "Reply with JSON {\"status\": \"answer\" | \"dont_know\" | \"no_answer\", \"value\": string}.\n"
    "- answer: value is only the answer itself, copied EXACTLY from the transcript (same spelling, same script), "
    "without lead-in or filler words such as \"my name is\", \"माझं नाव\", \"मेरा नाम\", \"I live in\", \"we go to\", "
    "\"आहे\", \"है\", \"okay\".\n"
    "- If the speaker repeats or corrects the answer, use the last complete version.\n"
    "- dont_know: the speaker does not know, does not remember or will not say. value \"\".\n"
    "- no_answer: the transcript holds no answer to this question (small talk, a question, something else). "
    "value \"\".\n"
    "Never translate, never add words, never guess."
)

# Few-shot examples (short, so they cost little and keep the model on the exact-copy rule).
EXAMPLES = [
    ({"question": "What is your full name?", "kind": "person name",
      "transcript": "Mazha poorn naav Harshal Shivaji Shirke."}, {"status": "answer", "value": "Harshal Shivaji Shirke"}),
    ({"question": "What is your address?", "kind": "address",
      "transcript": "Okay so we live in house 12, near the Maruti temple, Shivapur."},
     {"status": "answer", "value": "house 12, near the Maruti temple, Shivapur"}),
    ({"question": "What is your full name?", "kind": "person name",
      "transcript": "Achha karke diya hai waise usne."}, {"status": "no_answer", "value": ""}),
    ({"question": "What is the name of your PHC?", "kind": "health facility name",
      "transcript": "माहीत नाही बाई"}, {"status": "dont_know", "value": ""}),
]

SPAN_SCHEMA = {
    "type": "object",
    "properties": {"status": {"type": "string", "enum": ["answer", "dont_know", "no_answer"]}, "value": {"type": "string"}},
    "required": ["status", "value"],
    "additionalProperties": False,
}


class SpanAnswer(BaseModel):
    status: str
    value: str = ""


def field_kind(field: dict[str, Any]) -> str:
    fid = field["id"]
    if fid in ("name", "asha_name", "mpw_anm_name"):
        return "person name"
    if fid in ("phc", "sub_centre"):
        return "health facility name"
    if fid == "village":
        return "village or place name"
    return "address" if fid == "address" else field["label"]["en"]


class GroqLLM(LLMProvider):
    name = "groq"

    def __init__(self, api_key: str, model: str, base_url: str = GROQ_URL, timeout_s: float = 4.0) -> None:
        self.model = model
        self.client = httpx.AsyncClient(base_url=base_url, headers={"Authorization": f"Bearer {api_key}"},
                                        timeout=httpx.Timeout(timeout_s, connect=3.0))
        self._schema_ok = True  # strict JSON schema; falls back to plain JSON mode if the model rejects it

    async def _chat(self, messages: list[dict[str, str]], schema: dict[str, Any], name: str) -> str:
        body: dict[str, Any] = {"model": self.model, "messages": messages, "temperature": 0, "max_completion_tokens": 400}
        if self.model.startswith("openai/gpt-oss"):
            body.update(reasoning_effort="low", include_reasoning=False)
        body["response_format"] = ({"type": "json_schema", "json_schema": {"name": name, "strict": True, "schema": schema}}
                                   if self._schema_ok else {"type": "json_object"})
        t0 = time.perf_counter()
        r = await self.client.post("/chat/completions", json=body)
        if r.status_code == 400 and self._schema_ok and "response_format" in r.text:
            self._schema_ok = False  # this model has no strict schemas: plain JSON mode, still validated below
            return await self._chat(messages, schema, name)
        r.raise_for_status()
        log.info("groq %s %.0f ms", self.model, (time.perf_counter() - t0) * 1000)
        return r.json()["choices"][0]["message"]["content"] or ""

    async def extract_span(self, field: dict[str, Any], text: str, lang: str) -> dict[str, str] | None:
        """{"status": answer|dont_know|no_answer, "value": words copied from the transcript} or None on failure."""
        messages = [{"role": "system", "content": SPAN_SYSTEM}]
        for ask, reply in EXAMPLES:
            messages += [{"role": "user", "content": json.dumps(ask, ensure_ascii=False)},
                         {"role": "assistant", "content": json.dumps(reply, ensure_ascii=False)}]
        messages.append({"role": "user", "content": json.dumps(
            {"question": field["prompts"]["en"], "kind": field_kind(field), "transcript": text}, ensure_ascii=False)})
        try:
            ans = SpanAnswer.model_validate_json(await self._chat(messages, SPAN_SCHEMA, "answer_span"))
        except (httpx.HTTPError, ValidationError, KeyError, ValueError) as e:
            log.warning("groq span extraction failed: %s", type(e).__name__)
            return None
        if ans.status not in ("answer", "dont_know", "no_answer"):
            return None
        return {"status": ans.status, "value": ans.value.strip()}

    async def extract(self, field: dict[str, Any], text: str, lang: str) -> dict[str, Any] | None:
        """Same contract as the Anthropic adapter: a typed value for one field when the rules found nothing."""
        options = [{"value": o["value"], "meaning": o["label"]["en"]} for o in field.get("options", [])]
        schema = {"type": "object", "properties": {"value": value_schema(field), "confidence": {"type": "number"},
                                                   "evidence": {"type": "string"}},
                  "required": ["value", "confidence", "evidence"], "additionalProperties": False}
        prompt = json.dumps({"question": field["prompts"]["en"], "field_type": field["type"], "options": options,
                             "spoken_language": lang, "answer_transcript": text}, ensure_ascii=False)
        try:
            raw = await self._chat([{"role": "system", "content": VALUE_SYSTEM + " Reply with JSON."},
                                    {"role": "user", "content": prompt}], schema, "field_value")
            ans = LLMAnswer.model_validate_json(raw)
        except (httpx.HTTPError, ValidationError, KeyError, ValueError) as e:
            log.warning("groq extraction failed: %s", type(e).__name__)
            return None
        if ans.value is None:
            return None
        return {"value": ans.value, "confidence": min(ans.confidence, 0.9), "evidence": ans.evidence}
