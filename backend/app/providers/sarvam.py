"""Sarvam AI adapters (server-side key only).

STT: Realtime streaming WebSocket  wss://api.sarvam.ai/speech-to-text-realtime/ws  (model saaras:v4, interim results).
     Client sends {"event": "audio_input", "audio": <base64 raw linear16 PCM @16 kHz>} (~100 ms chunks);
     server sends transcript.partial / transcript.final / vad.speech_start / vad.speech_end / error.
     The older /speech-to-text/ws endpoint ({"audio": {"data", "sample_rate", "encoding": "audio/wav"}},
     responses {"type": "data"|"events"|"error"}) is also parsed, in case SARVAM_STT_URL points to it.
TTS: POST https://api.sarvam.ai/text-to-speech  {"text", "language_code", "model": "bulbul:v3"} -> {"audios": [b64 wav]}
Docs checked 2026-11-27; they change, so URL/model/mode are env-overridable.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
from typing import Any
from urllib.parse import urlencode

import httpx

from .base import STTProvider, TTSProvider

log = logging.getLogger("janwani.sarvam")
BCP47 = {"mr": "mr-IN", "hi": "hi-IN", "en": "en-IN"}
CHUNK_BYTES = 3200  # 100 ms of 16 kHz 16-bit mono


class SarvamSTT(STTProvider):
    name = "sarvam"
    accepts_audio = True

    def __init__(self, api_key: str, model: str = "saaras:v4") -> None:
        super().__init__()
        self.api_key = api_key
        self.model = model
        self.url = os.environ.get("SARVAM_STT_URL", "wss://api.sarvam.ai/speech-to-text-realtime/ws")
        self.mode = os.environ.get("SARVAM_STT_MODE", "codemix")
        self.ws: Any = None
        self.buf = bytearray()
        self.reader: asyncio.Task | None = None
        self.closing = False  # we closed the stream on purpose (language switch / end of session)

    async def start(self, lang: str, on_event) -> None:
        await super().start(lang, on_event)
        import websockets  # local import: only needed in real mode

        q = {"language_code": "auto" if lang == "auto" else BCP47.get(lang, "auto"), "model": self.model, "mode": self.mode,
             "sample_rate": 16000, "encoding": "linear16",
             # end an utterance after 600 ms of silence (default 1000): ASHA/family turns become separate segments
             "silence_duration_ms": int(os.environ.get("SARVAM_SILENCE_MS", "600"))}
        if "speech-to-text/ws" in self.url:  # legacy endpoint parameters
            q = {"language-code": BCP47.get(lang, "unknown"),  # "auto" -> unknown = auto-detect
                 "model": self.model, "mode": self.mode,
                 "sample_rate": 16000, "high_vad_sensitivity": "true", "vad_signals": "true",
                 "input_audio_codec": "pcm_s16le"}
        self.ws = await websockets.connect(f"{self.url}?{urlencode(q)}",
                                           additional_headers={"api-subscription-key": self.api_key},
                                           open_timeout=8)
        self.reader = asyncio.create_task(self._read())

    async def _read(self) -> None:
        try:
            async for raw in self.ws:
                msg = json.loads(raw)
                ev = msg.get("event") or msg.get("type")
                if ev != "transcript.partial":
                    log.debug("sarvam <- %s", str(msg)[:200])
                if ev == "transcript.partial":
                    await self.emit("partial", msg.get("text", ""), 0.9)
                elif ev == "transcript.final":
                    await self.emit("final", msg.get("text", ""), 0.9, language=msg.get("language"))
                elif ev == "vad.speech_start":
                    await self.emit("speech_start")
                elif ev == "vad.speech_end":
                    await self.emit("speech_end")
                elif ev == "data":  # legacy
                    text = (msg.get("data") or {}).get("transcript", "")
                    if text:
                        await self.emit("final", text, 0.9)
                elif ev == "events":  # legacy VAD
                    sig = (msg.get("data") or {}).get("signal_type")
                    await self.emit("speech_start" if sig == "START_SPEECH" else "speech_end")
                elif ev == "error":
                    await self.emit("error", str(msg.get("message") or msg.get("data")))
            if not self.closing:
                log.warning("sarvam stt stream closed by server")
                await self.emit("error", "Sarvam STT stream closed")
        except asyncio.CancelledError:
            raise
        except Exception as e:  # connection dropped -> session falls back
            if not self.closing:
                log.warning("sarvam stt reader stopped: %s", e)
                await self.emit("error", f"Sarvam STT disconnected: {e}")

    async def send_audio(self, pcm: bytes) -> None:
        if not self.ws:
            return
        self.buf.extend(pcm)
        while len(self.buf) >= CHUNK_BYTES:
            chunk, self.buf = bytes(self.buf[:CHUNK_BYTES]), self.buf[CHUNK_BYTES:]
            b64 = base64.b64encode(chunk).decode()
            if "speech-to-text/ws" in self.url:
                payload = {"audio": {"data": b64, "sample_rate": "16000", "encoding": "audio/wav"}}
            else:
                payload = {"event": "audio_input", "audio": b64}
            await self.ws.send(json.dumps(payload))

    async def stop(self) -> None:
        """Close the stream. May be called from inside our own reader task (a language switch is detected while
        handling a transcript), so never cancel the current task: closing the socket ends the read loop."""
        self.closing = True
        ws, self.ws = self.ws, None
        if ws:
            try:
                await ws.send(json.dumps({"event": "end"}))
                await ws.close()
            except Exception:
                pass
        if self.reader and self.reader is not asyncio.current_task():
            self.reader.cancel()


# One voice per language (bulbul:v3 speakers Sarvam recommends for that language; female, like the ASHA), a
# slightly unhurried pace for Marathi/Hindi, and a little more expressiveness than the default so questions sound
# conversational rather than read out. Override with SARVAM_TTS_SPEAKER_MR / _HI / _EN, SARVAM_TTS_PACE_<LANG>,
# SARVAM_TTS_TEMPERATURE.
VOICES = {
    "mr": {"speaker": "ritu", "pace": 0.95},
    "hi": {"speaker": "priya", "pace": 0.95},
    "en": {"speaker": "ishita", "pace": 1.0},
}


def voice_for(lang: str) -> dict[str, Any]:
    v = dict(VOICES.get(lang, VOICES["en"]))
    key = lang.upper()
    v["speaker"] = os.environ.get(f"SARVAM_TTS_SPEAKER_{key}", v["speaker"]).strip().lower()
    v["pace"] = float(os.environ.get(f"SARVAM_TTS_PACE_{key}", v["pace"]))
    v["temperature"] = float(os.environ.get("SARVAM_TTS_TEMPERATURE", 0.7))
    return v


class SarvamTTS(TTSProvider):
    name = "sarvam"
    server_side = True

    def __init__(self, api_key: str) -> None:
        self.api_key = api_key

    def request_body(self, text: str, lang: str) -> dict[str, Any]:
        return {"text": text[:2500], "language_code": BCP47.get(lang, "en-IN"),
                "model": os.environ.get("SARVAM_TTS_MODEL", "bulbul:v3"),
                "enable_preprocessing": True,  # numbers, dates and English words read naturally
                **voice_for(lang)}

    async def synthesize(self, text: str, lang: str) -> bytes | None:
        body = self.request_body(text, lang)
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.post("https://api.sarvam.ai/text-to-speech",
                                  headers={"api-subscription-key": self.api_key}, json=body)
            if r.status_code == 400 and "speaker" in r.text.lower():  # unknown voice for this model: default voice
                log.warning("Sarvam TTS rejected speaker %r; using the default voice", body.get("speaker"))
                body.pop("speaker", None)
                r = await client.post("https://api.sarvam.ai/text-to-speech",
                                      headers={"api-subscription-key": self.api_key}, json=body)
            r.raise_for_status()
            audios = r.json().get("audios") or []
            return base64.b64decode(audios[0]) if audios else None
