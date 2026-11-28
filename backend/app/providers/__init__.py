"""Config-driven provider selection. A missing key never crashes: we fall back and report "key not set"."""
from __future__ import annotations

import os
from typing import Any

from ..config import settings
from .base import LLMProvider, STTProvider, TTSProvider
from .mock import BrowserSTT, BrowserTTS, MockLLM, MockSTT

KEYS = {"sarvam": "SARVAM_API_KEY", "wispr": "WISPR_API_KEY", "anthropic": "LLM_API_KEY"}


def _key(provider: str) -> str:
    return {"sarvam": settings.sarvam_api_key, "wispr": settings.wispr_api_key}.get(provider, "")


def stt_status() -> dict[str, Any]:
    """Which STT the session will use, and why (shown in the UI)."""
    want = settings.stt_provider
    if settings.mock or want == "mock":
        return {"requested": want, "active": "mock", "warning": None}
    if want in ("sarvam", "wispr") and not _key(want):
        return {"requested": want, "active": "browser",
                "warning": f"{KEYS[want]} not set: using browser speech recognition instead."}
    if want not in ("sarvam", "wispr", "browser"):
        return {"requested": want, "active": "browser", "warning": f"Unknown STT_PROVIDER '{want}', using browser."}
    return {"requested": want, "active": want, "warning": None}


def make_stt(active: str | None = None) -> STTProvider:
    active = active or stt_status()["active"]
    if active == "sarvam":
        from .sarvam import SarvamSTT
        return SarvamSTT(settings.sarvam_api_key, settings.sarvam_stt_model)
    if active == "wispr":
        from .wispr import WisprSTT
        return WisprSTT(settings.wispr_api_key)
    if active == "browser":
        return BrowserSTT()
    return MockSTT(word_delay=float(os.environ.get("MOCK_STT_WORD_DELAY", "0.06")))


def llm_status() -> dict[str, Any]:
    """LLM_PROVIDER: groq (small fast extractor, GROQ_API_KEY) | anthropic (LLM_API_KEY) | mock. Without a usable key
    the rule extractor works alone and unclear answers are marked for the ASHA to check."""
    if settings.mock or settings.llm_provider in ("mock", "none", ""):
        return {"active": "mock", "warning": None}
    if settings.llm_provider == "groq":
        if not settings.groq_api_key:
            return {"active": "mock", "warning": "GROQ_API_KEY not set: rule extractor only (unclear answers go to review)."}
        return {"active": "groq", "model": settings.groq_model, "warning": None}
    if settings.llm_provider not in ("anthropic", "claude"):
        return {"active": "mock", "warning": f"Unsupported LLM_PROVIDER '{settings.llm_provider}': rule extractor only."}
    if not settings.llm_api_key:
        return {"active": "mock", "warning": "LLM_API_KEY not set: rule extractor only (unsure answers go to review)."}
    return {"active": "anthropic", "warning": None}


_GROQ: LLMProvider | None = None


def make_llm() -> LLMProvider:
    global _GROQ
    active = llm_status()["active"]
    if active == "groq":
        if _GROQ is None:  # one shared HTTP client (connection reuse keeps each call fast)
            from .groq import GroqLLM
            _GROQ = GroqLLM(settings.groq_api_key, settings.groq_model)
        return _GROQ
    if active == "anthropic":
        try:
            from .llm import AnthropicLLM
            return AnthropicLLM(settings.llm_api_key, settings.llm_model)
        except ImportError:
            pass
    return MockLLM()


def tts_status() -> dict[str, Any]:
    if settings.tts_provider == "sarvam":
        if settings.mock:
            return {"active": "browser", "warning": None}
        if not settings.sarvam_api_key:
            return {"active": "browser", "warning": "SARVAM_API_KEY not set: using the browser voice for TTS."}
        return {"active": "sarvam", "warning": None}
    return {"active": "browser", "warning": None}


def make_tts() -> TTSProvider:
    if tts_status()["active"] == "sarvam":
        from .sarvam import SarvamTTS
        return SarvamTTS(settings.sarvam_api_key)
    return BrowserTTS()
