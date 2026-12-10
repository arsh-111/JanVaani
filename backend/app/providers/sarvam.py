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

from .. import speechstatus
from .base import STTProvider, TTSProvider

log = logging.getLogger("JanVaani.sarvam")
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
        self.last_sent = 0.0  # monotonic time of the last message to Sarvam (keep-alive)
        self.keepalive: asyncio.Task | None = None
        self._lost_reported = False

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
        self.last_sent = asyncio.get_running_loop().time()
        from .. import audiogate

        if audiogate.enabled():  # silence is no longer streamed: keep the connection alive during long pauses
            self.keepalive = asyncio.create_task(self._keepalive(audiogate.keepalive_s()))

    async def _keepalive(self, every: float) -> None:
        """Sarvam closes the stream after 60 s without audio; ping when nothing was sent for `every` seconds."""
        loop = asyncio.get_running_loop()
        try:
            while self.ws is not None and not self.closing:
                await asyncio.sleep(max(0.5, every - (loop.time() - self.last_sent)))
                ws = self.ws
                if ws is None or self.closing:
                    return
                if loop.time() - self.last_sent >= every:
                    await ws.send(json.dumps({"event": "ping"}))
                    self.last_sent = loop.time()
        except asyncio.CancelledError:
            raise
        except Exception as e:  # the reader reports a dropped connection; nothing else to do here
            log.debug("sarvam keep-alive stopped: %s", e)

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
                    speechstatus.ok("stt")
                    await self.emit("final", msg.get("text", ""), 0.9, language=msg.get("language"))
                elif ev == "vad.speech_start":
                    await self.emit("speech_start")
                elif ev == "vad.speech_end":
                    await self.emit("speech_end")
                elif ev == "session.end":  # server-authoritative billed audio for this stream
                    log.info("sarvam stt session.end billed_audio_s=%s", msg.get("audio_duration_s"))
                elif ev == "data":  # legacy
                    text = (msg.get("data") or {}).get("transcript", "")
                    if text:
                        await self.emit("final", text, 0.9)
                elif ev == "events":  # legacy VAD
                    sig = (msg.get("data") or {}).get("signal_type")
                    await self.emit("speech_start" if sig == "START_SPEECH" else "speech_end")
                elif ev == "error":
                    speechstatus.failed("stt", str(msg.get("message") or msg.get("data")))
                    await self.emit("error", str(msg.get("message") or msg.get("data")))
            if not self.closing and not self._lost_reported:
                self._lost_reported = True
                log.warning("sarvam stt stream closed by server")
                await self.emit("error", "Sarvam STT stream closed")
        except asyncio.CancelledError:
            raise
        except Exception as e:  # connection dropped -> session falls back
            if not self.closing:
                speechstatus.failed("stt", str(e))
            if not self.closing and not self._lost_reported:
                self._lost_reported = True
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
            try:
                await self.ws.send(json.dumps(payload))
            except Exception as e:  # stream dropped (credits exhausted, network): stop sending, session falls back
                await self._lost(e)
                return
            self.last_sent = asyncio.get_running_loop().time()

    async def _lost(self, e: Exception) -> None:
        """The stream is gone. Drop further audio and report it once (the reader may already have), so the session
        switches the browser to its own speech recognition instead of the interview failing."""
        self.ws = None
        self.buf.clear()
        if self.closing or self._lost_reported:
            return
        self._lost_reported = True
        speechstatus.failed("stt", str(e))
        log.warning("sarvam stt stream lost while sending: %s", type(e).__name__)
        await self.emit("error", f"Sarvam STT disconnected: {type(e).__name__}")

    async def stop(self) -> None:
        """Close the stream. May be called from inside our own reader task (a language switch is detected while
        handling a transcript), so never cancel the current task: closing the socket ends the read loop."""
        self.closing = True
        if self.keepalive and self.keepalive is not asyncio.current_task():
            self.keepalive.cancel()
        ws, self.ws = self.ws, None
        if ws:
            try:
                await ws.send(json.dumps({"event": "end"}))
                await ws.close()
            except Exception:
                pass
        if self.reader and self.reader is not asyncio.current_task():
            self.reader.cancel()


# Sarvam's default bulbul:v3 voice, as originally used. A voice can still be chosen per language without code
# changes (SARVAM_TTS_SPEAKER_MR / _HI / _EN, SARVAM_TTS_PACE_<LANG>, SARVAM_TTS_TEMPERATURE); unset = default.
def voice_for(lang: str) -> dict[str, Any]:
    key = lang.upper()
    v: dict[str, Any] = {}
    if os.environ.get(f"SARVAM_TTS_SPEAKER_{key}"):
        v["speaker"] = os.environ[f"SARVAM_TTS_SPEAKER_{key}"].strip().lower()
    if os.environ.get(f"SARVAM_TTS_PACE_{key}"):
        v["pace"] = float(os.environ[f"SARVAM_TTS_PACE_{key}"])
    if os.environ.get("SARVAM_TTS_TEMPERATURE"):
        v["temperature"] = float(os.environ["SARVAM_TTS_TEMPERATURE"])
    return v


class SarvamTTS(TTSProvider):
    name = "sarvam"
    server_side = True

    def __init__(self, api_key: str) -> None:
        self.api_key = api_key

    def request_body(self, text: str, lang: str) -> dict[str, Any]:
        return {"text": text[:2500], "language_code": BCP47.get(lang, "en-IN"),
                "model": os.environ.get("SARVAM_TTS_MODEL", "bulbul:v3"),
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
            if r.status_code >= 400:
                speechstatus.failed("tts", f"{r.status_code} {r.text[:200]}")
            r.raise_for_status()
            speechstatus.ok("tts")
            audios = r.json().get("audios") or []
            return base64.b64decode(audios[0]) if audios else None


# ------------------------------------------------------------------ text translation (form wording, one-time)
# POST https://api.sarvam.ai/translate {"input", "source_language_code", "target_language_code", "model"} ->
# {"translated_text"}. mayura:v1 takes up to 1000 characters per call. Used only for a form's printed wording
# (labels, questions, options) when a supervisor translates a draft: never for anything a family said.
TRANSLATE_URL = os.environ.get("SARVAM_TRANSLATE_URL", "https://api.sarvam.ai/translate")
TRANSLATE_MAX = 1000


def translate_texts(api_key: str, texts: list[str], src: str, tgt: str, deadline: float,
                    workers: int = 6) -> dict[str, str]:
    """Translate each text src -> tgt (en | hi | mr). Returns only the texts that were translated before
    `deadline` (time.monotonic()); a failure or a text over the limit is simply left out (the caller falls back)."""
    import time
    from concurrent.futures import ThreadPoolExecutor

    model = os.environ.get("SARVAM_TRANSLATE_MODEL", "mayura:v1")
    out: dict[str, str] = {}
    todo = [t for t in dict.fromkeys(texts) if t.strip() and len(t) <= TRANSLATE_MAX]
    if not api_key or not todo:
        return out

    with httpx.Client(timeout=20, headers={"api-subscription-key": api_key}) as client:
        def one(text: str) -> tuple[str, str | None]:
            body = {"input": text, "source_language_code": BCP47[src], "target_language_code": BCP47[tgt],
                    "model": model, "mode": "formal"}
            for attempt in range(3):
                if time.monotonic() > deadline:
                    return text, None
                try:
                    r = client.post(TRANSLATE_URL, json=body)
                except httpx.HTTPError:
                    return text, None
                if r.status_code == 429 or r.status_code >= 500:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                if r.status_code >= 400:
                    log.warning("Sarvam translate %s->%s refused: %s", src, tgt, r.status_code)  # no text logged
                    return text, None
                got = (r.json().get("translated_text") or "").strip()
                return text, got or None
            return text, None

        with ThreadPoolExecutor(max_workers=workers) as pool:
            for text, got in pool.map(one, todo):
                if got:
                    out[text] = got
    return out
