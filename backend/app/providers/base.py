"""Provider interfaces. Concrete adapters are chosen from env config in providers/__init__.py."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any, Awaitable, Callable

if TYPE_CHECKING:
    from ..burst import BurstSpan

# STT events passed to the session: {"kind": "partial"|"final"|"speech_start"|"speech_end"|"error", "text", "confidence"}
STTCallback = Callable[[dict[str, Any]], Awaitable[None]]


class STTProvider(ABC):
    name = "base"
    accepts_audio = False  # server receives 16 kHz 16-bit mono PCM from the browser and relays it
    client_side = False  # recognition happens in the browser (Web Speech API); server receives text

    def __init__(self) -> None:
        self.on_event: STTCallback | None = None
        self.lang = "mr"

    async def start(self, lang: str, on_event: STTCallback) -> None:
        self.lang, self.on_event = lang, on_event

    async def send_audio(self, pcm: bytes) -> None:  # noqa: B027
        pass

    async def send_text(self, text: str, confidence: float | None = None, final: bool = True) -> None:  # noqa: B027
        """Typed/mock utterances and browser-recognised text enter here."""

    async def speech_end(self) -> None:  # noqa: B027
        pass

    async def stop(self) -> None:  # noqa: B027
        pass

    async def emit(self, kind: str, text: str = "", confidence: float = 1.0, **extra: Any) -> None:
        if self.on_event:
            await self.on_event({"kind": kind, "text": text, "confidence": confidence, "provider": self.name, **extra})


class LLMProvider(ABC):
    name = "base"

    @abstractmethod
    async def extract(self, field: dict[str, Any], text: str, lang: str) -> dict[str, Any] | None:
        """Return {"value": ..., "confidence": float} for this ONE field, or None if unsure/failed."""

    async def extract_span(self, field: dict[str, Any], text: str, lang: str) -> dict[str, str] | None:
        """Free-text answers: {"status": "answer" | "dont_know" | "no_answer", "value": words copied from the
        transcript}, or None when this provider cannot do it (then the rule result is kept)."""
        return None

    async def extract_burst(self, candidate_fields: list[dict[str, Any]], text: str, lang: str) -> list[BurstSpan] | None:
        """Return copied answer spans for the supplied fields when supported."""
        return None

    async def extract_webform(self, fields: list[dict[str, Any]], text: str, lang: str) -> list[dict[str, Any]] | None:
        """Browser-extension forms: [{"field_id", "value", "evidence"}] for the fields answered, or None when this
        provider cannot do it (then only the rules fill the page). The caller verifies every item."""
        return None


class TTSProvider(ABC):
    name = "base"
    server_side = False

    async def synthesize(self, text: str, lang: str) -> bytes | None:
        return None
