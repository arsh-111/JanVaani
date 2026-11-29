"""Silence filter for streaming STT (cost): the browser sends audio only around speech (see frontend lib/vad.ts).

Switch: STT_SEND_SILENCE_FILTER=true|false (default true; false = every chunk is streamed, exactly as before).
Timings (ms): STT_PRE_ROLL_MS (400), STT_HANGOVER_MS (1000), STT_TAIL_SILENCE_MS (300), STT_KEEPALIVE_S (20).

Sarvam's realtime STT ends an utterance after SARVAM_SILENCE_MS (600) of silence *in the stream* and has no flush in
VAD mode, so the hangover is kept longer than that (Sarvam still hears the silence that closes the turn), plus a short
digital-silence tail. While nothing is sent, the server pings Sarvam so its 60 s inactivity timeout never fires.
Metering logs seconds only (never audio or text)."""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any

log = logging.getLogger("JanVaani.audio")
BYTES_PER_S = 32000  # 16 kHz, 16-bit, mono


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def enabled() -> bool:
    return os.environ.get("STT_SEND_SILENCE_FILTER", "true").strip().lower() not in ("0", "false", "no", "off")


def keepalive_s() -> int:
    return max(1, _int("STT_KEEPALIVE_S", 20))


def config() -> dict[str, Any]:
    silence = _int("SARVAM_SILENCE_MS", 600)
    hangover = _int("STT_HANGOVER_MS", 1000)
    if hangover < silence + 200:  # never shorter than Sarvam's end-of-utterance silence (+ margin)
        log.warning("STT_HANGOVER_MS=%s is shorter than SARVAM_SILENCE_MS+200; using %s", hangover, silence + 200)
        hangover = silence + 200
    return {"enabled": enabled(), "pre_roll_ms": max(0, _int("STT_PRE_ROLL_MS", 400)), "hangover_ms": hangover,
            "tail_ms": max(0, _int("STT_TAIL_SILENCE_MS", 300))}


@dataclass
class Meter:
    """Per interview: seconds of mic audio captured in the browser vs seconds actually sent to STT."""
    record_id: str
    received_bytes: int = 0  # audio that reached the server (and was relayed to STT)
    captured_ms: int = 0  # reported by the browser (only when the filter is on)
    reported_sent_ms: int = 0

    def add_audio(self, n: int) -> None:
        self.received_bytes += n

    def add_report(self, data: dict[str, Any]) -> None:
        try:
            self.captured_ms += max(0, int(data.get("captured_ms", 0)))
            self.reported_sent_ms += max(0, int(data.get("sent_ms", 0)))
        except (TypeError, ValueError):
            pass

    def summary(self) -> dict[str, Any]:
        sent_s = round(self.received_bytes / BYTES_PER_S, 1)
        captured_s = round(self.captured_ms / 1000, 1) if self.captured_ms else sent_s
        saved = round(100 * (1 - sent_s / captured_s), 1) if captured_s else 0.0
        return {"record": self.record_id[:8], "filter": enabled(), "captured_s": captured_s, "sent_s": sent_s,
                "saved_pct": max(0.0, saved)}

    def log(self) -> None:
        if self.received_bytes or self.captured_ms:
            s = self.summary()
            log.info("stt audio record=%s filter=%s captured_s=%s sent_s=%s saved_pct=%s",
                     s["record"], s["filter"], s["captured_s"], s["sent_s"], s["saved_pct"])
