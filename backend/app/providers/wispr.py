"""Wispr Flow adapter (OPTIONAL, experimental).

Wispr's API is exclusive-access (org approval), built for single-speaker dictation, and wants 16 kHz int16 PCM
labelled "wav". Protocol per api-docs.wisprflow.ai (checked 2026-11-27):
  connect wss://platform-api.wisprflow.ai/api/v1/dash/ws?api_key=Bearer%20<KEY>
  -> {"type": "auth", "access_token": ..., "language": [...]}
  -> {"type": "append", "position": n, "audio_packets": {"packets": [b64], "volumes": [v], "packet_duration": 1.0,
      "audio_encoding": "wav", "byte_encoding": "base64"}}
  -> {"type": "commit", "total_packets": n}   <- {"status": "text", "final": bool, "body": {"text": ...}}
Because it is dictation-oriented, we open one socket per utterance and commit on end-of-speech.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
from array import array
from typing import Any
from urllib.parse import quote

from .base import STTProvider

log = logging.getLogger("JanVaani.wispr")
PACKET_BYTES = 32000  # 1 s of 16 kHz int16 mono; all packets must have equal duration


class WisprSTT(STTProvider):
    name = "wispr"
    accepts_audio = True

    def __init__(self, api_key: str) -> None:
        super().__init__()
        self.api_key = api_key
        self.ws: Any = None
        self.position = 0
        self.buf = bytearray()
        self.reader: asyncio.Task | None = None

    async def _open(self) -> None:
        import websockets

        url = "wss://platform-api.wisprflow.ai/api/v1/dash/ws?api_key=" + quote(f"Bearer {self.api_key}")
        self.ws = await websockets.connect(url, open_timeout=8)
        langs = ["mr", "hi", "en"] if self.lang == "auto" else [self.lang]  # code-mixed speech: allow all three
        await self.ws.send(json.dumps({"type": "auth", "access_token": self.api_key, "language": langs}))
        self.position = 0
        self.reader = asyncio.create_task(self._read(self.ws))

    async def _read(self, ws: Any) -> None:
        try:
            async for raw in ws:
                msg = json.loads(raw)
                if msg.get("status") == "text":
                    text = (msg.get("body") or {}).get("text", "")
                    await self.emit("final" if msg.get("final") else "partial", text, 0.88)
                elif msg.get("status") == "error":
                    await self.emit("error", f"Wispr error: {msg}")
        except Exception as e:
            log.warning("wispr reader stopped: %s", e)

    async def send_audio(self, pcm: bytes) -> None:
        if self.ws is None:
            await self._open()
        self.buf.extend(pcm)
        while len(self.buf) >= PACKET_BYTES:
            packet, self.buf = bytes(self.buf[:PACKET_BYTES]), self.buf[PACKET_BYTES:]
            samples = array("h", packet)
            volume = (sum(abs(s) for s in samples) / max(len(samples), 1)) / 32768
            await self.ws.send(json.dumps({"type": "append", "position": self.position, "audio_packets": {
                "packets": [base64.b64encode(packet).decode()], "volumes": [round(volume, 3)],
                "packet_duration": 1.0, "audio_encoding": "wav", "byte_encoding": "base64"}}))
            self.position += 1

    async def speech_end(self) -> None:
        if self.ws is None:
            return
        if self.buf:  # pad the last packet to the fixed duration
            await self.send_audio(bytes(PACKET_BYTES - len(self.buf)))
        await self.ws.send(json.dumps({"type": "commit", "total_packets": self.position}))
        self.ws = None  # server closes after the final; next utterance opens a new socket

    async def stop(self) -> None:
        await self.speech_end()
        if self.reader:
            self.reader.cancel()
