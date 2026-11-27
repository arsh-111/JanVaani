"""Optional translation of questions the lexicon does not know (Sarvam Translate). Without a key: English is kept."""
from __future__ import annotations

import httpx

from ..config import settings

_CODES = {"mr": "mr-IN", "hi": "hi-IN", "en": "en-IN"}


def sarvam_translator():
    if settings.ai_mode != "real" or not settings.sarvam_api_key:
        return None

    def translate(text: str, lang: str) -> str | None:
        r = httpx.post("https://api.sarvam.ai/translate", timeout=20,
                       headers={"api-subscription-key": settings.sarvam_api_key},
                       json={"input": text, "source_language_code": "en-IN", "target_language_code": _CODES[lang],
                             "model": "mayura:v1"})
        r.raise_for_status()
        return r.json().get("translated_text")

    return translate
