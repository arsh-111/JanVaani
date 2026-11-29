"""Optional LLM extraction (Claude via the official Anthropic SDK). Called only when the rule extractor is unsure.

The model fills ONE known field, constrained by a JSON schema built from that field's options; the reply is then
validated by Pydantic. Invalid JSON -> retry once -> give up (field marked "needs review"). Scores are never
computed by the LLM.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Optional

from pydantic import BaseModel, Field, ValidationError

from .base import LLMProvider

log = logging.getLogger("JanVaani.llm")


class LLMAnswer(BaseModel):
    value: Optional[Any] = None
    confidence: float = Field(ge=0, le=1)
    evidence: str = ""


def value_schema(field: dict[str, Any]) -> dict[str, Any]:
    t = field["type"]
    if t in ("choice", "yesno"):
        return {"anyOf": [{"type": "string", "enum": [o["value"] for o in field["options"]]}, {"type": "null"}]}
    if t == "multi":
        return {"anyOf": [{"type": "array", "items": {"type": "string", "enum": [o["value"] for o in field["options"]]}},
                          {"type": "null"}]}
    if t == "int":
        return {"anyOf": [{"type": "integer"}, {"type": "null"}]}
    if t == "number":
        return {"anyOf": [{"type": "number"}, {"type": "null"}]}
    return {"anyOf": [{"type": "string"}, {"type": "null"}]}


SYSTEM = (
    "You map one answer from a household health survey conversation (Marathi, Hindi, English or code-mixed) onto ONE "
    "form field. Return the value only if the speaker clearly stated it; otherwise return null. Never guess, never "
    "diagnose, never compute scores. Confidence is your probability that the value is what the speaker meant."
)


class AnthropicLLM(LLMProvider):
    name = "anthropic"

    def __init__(self, api_key: str, model: str) -> None:
        import anthropic

        self.client = anthropic.AsyncAnthropic(api_key=api_key, max_retries=1, timeout=20)
        self.model = model

    async def _call(self, field: dict[str, Any], text: str, lang: str) -> str:
        options = [{"value": o["value"], "meaning": o["label"]["en"]} for o in field.get("options", [])]
        prompt = json.dumps({"question": field["prompts"]["en"], "field_type": field["type"], "options": options,
                             "spoken_language": lang, "answer_transcript": text}, ensure_ascii=False)
        resp = await self.client.messages.create(
            model=self.model,
            max_tokens=1024,
            system=SYSTEM,
            messages=[{"role": "user", "content": prompt}],
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": {
                "type": "object",
                "properties": {"value": value_schema(field), "confidence": {"type": "number"},
                               "evidence": {"type": "string"}},
                "required": ["value", "confidence", "evidence"],
                "additionalProperties": False}}},
            # Server-side fallback if a safety classifier declines on this model.
            extra_headers={"anthropic-beta": "server-side-fallback-2026-07-01"},
            extra_body={"fallbacks": "default"},
        )
        if resp.stop_reason == "refusal":
            return ""
        return next((b.text for b in resp.content if b.type == "text"), "")

    async def extract(self, field: dict[str, Any], text: str, lang: str) -> dict[str, Any] | None:
        import anthropic

        for attempt in (1, 2):  # invalid JSON -> retry once
            try:
                raw = await self._call(field, text, lang)
                ans = LLMAnswer.model_validate_json(raw)
                if ans.value is None:
                    return None
                return {"value": ans.value, "confidence": min(ans.confidence, 0.9), "evidence": ans.evidence}
            except ValidationError as e:
                log.warning("LLM returned invalid JSON (attempt %s): %s", attempt, e)
            except anthropic.RateLimitError as e:
                log.warning("LLM rate limited: %s", e)
                return None
            except anthropic.APIStatusError as e:
                log.warning("LLM API error %s: %s", e.status_code, e)
                return None
            except anthropic.APIConnectionError as e:
                log.warning("LLM unreachable: %s", e)
                return None
        return None
