"""Runtime configuration. Everything is env-driven; defaults give a keyless mock demo."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


@dataclass
class Settings:
    ai_mode: str = field(default_factory=lambda: _env("AI_MODE", "mock").lower())
    stt_provider: str = field(default_factory=lambda: _env("STT_PROVIDER", "mock").lower())
    tts_provider: str = field(default_factory=lambda: _env("TTS_PROVIDER", "browser").lower())
    llm_provider: str = field(default_factory=lambda: _env("LLM_PROVIDER", "mock").lower())
    sarvam_api_key: str = field(default_factory=lambda: _env("SARVAM_API_KEY"))
    sarvam_stt_model: str = field(default_factory=lambda: _env("SARVAM_STT_MODEL", "saaras:v4"))
    # Browser extension: seconds of speech each user may send to Sarvam per day (India time); then browser speech.
    webform_stt_daily_seconds: int = field(default_factory=lambda: int(_env("WEBFORM_STT_DAILY_SECONDS", "1800") or 1800))
    wispr_api_key: str = field(default_factory=lambda: _env("WISPR_API_KEY"))
    llm_api_key: str = field(default_factory=lambda: _env("LLM_API_KEY") or _env("ANTHROPIC_API_KEY"))
    llm_model: str = field(default_factory=lambda: _env("LLM_MODEL", "claude-opus-5-5"))
    groq_api_key: str = field(default_factory=lambda: _env("GROQ_API_KEY"))
    groq_model: str = field(default_factory=lambda: _env("GROQ_MODEL", "openai/gpt-oss-20b"))
    # Free-text answers: how long the background AI clean-up may take before the rule result is kept as is.
    ai_refine_timeout_s: float = field(default_factory=lambda: float(_env("AI_REFINE_TIMEOUT_S", "3") or 3))
    database_url: str = field(default_factory=lambda: _env("DATABASE_URL", f"sqlite:///{APP_DIR.parent / 'data' / 'JanVaani.db'}"))
    secret_key: str = field(default_factory=lambda: _env("SECRET_KEY", "dev-only-change-me"))
    cors_origins: str = field(default_factory=lambda: _env("CORS_ORIGINS", "*"))

    def __post_init__(self) -> None:
        # In mock mode, every provider is mock regardless of the other switches.
        if self.ai_mode != "real":
            self.ai_mode = "mock"
            self.stt_provider = "mock"
            self.llm_provider = "mock"
            if self.tts_provider == "sarvam":
                self.tts_provider = "browser"

    @property
    def mock(self) -> bool:
        return self.ai_mode == "mock"


settings = Settings()


def reload_settings() -> Settings:
    global settings
    settings = Settings()
    return settings
