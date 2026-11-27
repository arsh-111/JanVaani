"""Deterministic keyless providers so the whole flow demos with zero API keys."""
from __future__ import annotations

import asyncio
import re
from typing import Any

from .base import LLMProvider, STTProvider, TTSProvider

NOISY_TAG = re.compile(r"\[(noisy|mumble)\]", re.I)


class MockSTT(STTProvider):
    """Treats a typed / picked sample utterance as speech: streams it word by word as partials, then a final.

    Put "[noisy]" in an utterance to simulate a low-confidence (noisy) recognition."""
    name = "mock"

    def __init__(self, word_delay: float = 0.06) -> None:
        super().__init__()
        self.word_delay = word_delay

    async def send_text(self, text: str, confidence: float | None = None, final: bool = True) -> None:
        noisy = bool(NOISY_TAG.search(text))
        clean = NOISY_TAG.sub("", text).strip()
        conf = confidence if confidence is not None else (0.45 if noisy else 0.96)
        await self.emit("speech_start")
        words = clean.split()
        for i in range(1, len(words)):
            await self.emit("partial", " ".join(words[:i]), conf)
            if self.word_delay:
                await asyncio.sleep(self.word_delay)
        await self.emit("final", clean, conf, noisy=noisy)
        await self.emit("speech_end")


class BrowserSTT(STTProvider):
    """Web Speech API runs in the browser (Chrome, needs internet, no key). The server just receives its text."""
    name = "browser"
    client_side = True

    async def send_text(self, text: str, confidence: float | None = None, final: bool = True) -> None:
        # Chrome often reports confidence 0 for some languages; treat "unknown" as 0.85 rather than "unheard".
        conf = confidence if confidence and confidence > 0 else 0.85
        await self.emit("final" if final else "partial", text, conf)


class MockLLM(LLMProvider):
    """The mock LLM never invents values: if the rule extractor was unsure, the field stays unsure."""
    name = "mock"

    async def extract(self, field: dict[str, Any], text: str, lang: str) -> dict[str, Any] | None:
        return None


class BrowserTTS(TTSProvider):
    name = "browser"  # speechSynthesis in the browser; nothing to do server-side
