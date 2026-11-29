"""Silence filter for streaming STT: switch + timings, Sarvam keep-alive during pauses, and metering (seconds only)."""
import asyncio
import json
import logging

from app import audiogate
from app.providers.sarvam import SarvamSTT

from .test_integration import client, login, read_until  # noqa: F401  (fixture re-use)


def test_config_defaults_and_switch(monkeypatch):
    for k in ("STT_SEND_SILENCE_FILTER", "STT_PRE_ROLL_MS", "STT_HANGOVER_MS", "STT_TAIL_SILENCE_MS", "SARVAM_SILENCE_MS"):
        monkeypatch.delenv(k, raising=False)
    assert audiogate.config() == {"enabled": True, "pre_roll_ms": 400, "hangover_ms": 1000, "tail_ms": 300}
    monkeypatch.setenv("STT_SEND_SILENCE_FILTER", "false")
    assert audiogate.config()["enabled"] is False


def test_hangover_never_shorter_than_sarvams_end_of_utterance_silence(monkeypatch):
    monkeypatch.setenv("SARVAM_SILENCE_MS", "600")
    monkeypatch.setenv("STT_HANGOVER_MS", "300")
    assert audiogate.config()["hangover_ms"] == 800


def test_meter_counts_seconds_only():
    m = audiogate.Meter("abcdef1234")
    m.add_report({"captured_ms": 600_000, "sent_ms": 150_000})
    m.add_audio(150 * audiogate.BYTES_PER_S)
    assert m.summary() == {"record": "abcdef12", "filter": audiogate.enabled(), "captured_s": 600.0, "sent_s": 150.0,
                           "saved_pct": 75.0}


class FakeSarvamWS:
    def __init__(self):
        self.sent: list[dict] = []
        self.closed = asyncio.Event()

    async def send(self, raw):
        self.sent.append(json.loads(raw))

    async def close(self):
        self.closed.set()

    def __aiter__(self):
        return self

    async def __anext__(self):
        await self.closed.wait()
        raise StopAsyncIteration


def _run_stt(monkeypatch, filter_on: bool, seconds: float, audio_every: float | None = None):
    import websockets

    fake = FakeSarvamWS()

    async def connect(*a, **k):
        return fake

    monkeypatch.setattr(websockets, "connect", connect)
    monkeypatch.setenv("STT_SEND_SILENCE_FILTER", "true" if filter_on else "false")
    monkeypatch.setenv("STT_KEEPALIVE_S", "1")

    async def main():
        stt = SarvamSTT("k")

        async def on_event(ev):
            pass

        await stt.start("mr", on_event)
        t = 0.0
        while t < seconds:
            await asyncio.sleep(0.25)
            t += 0.25
            if audio_every and abs(t % audio_every) < 1e-9:
                await stt.send_audio(b"\0" * 3200)
        await stt.stop()

    asyncio.run(main())
    return fake.sent


def test_long_pause_keeps_the_sarvam_stream_alive_with_pings(monkeypatch):
    sent = _run_stt(monkeypatch, True, 3.6)
    pings = [m for m in sent if m.get("event") == "ping"]
    assert 2 <= len(pings) <= 4 and sent[-1] == {"event": "end"}


def test_no_ping_while_audio_flows_and_none_when_filter_off(monkeypatch):
    assert not [m for m in _run_stt(monkeypatch, True, 2.5, audio_every=0.5) if m.get("event") == "ping"]
    assert not [m for m in _run_stt(monkeypatch, False, 2.5) if m.get("event") == "ping"]


def test_session_announces_the_gate_and_logs_seconds_without_content(client, caplog):  # noqa: F811
    token = login(client)
    rid = client.post("/api/sessions", json={"lang": "mr"}, headers={"Authorization": f"Bearer {token}"}).json()["record_id"]
    seen: list[dict] = []
    with caplog.at_level(logging.INFO, logger="JanVaani.audio"):
        with client.websocket_connect(f"/ws/session/{rid}?token={token}&lang=mr&conv=auto&mode=manual") as ws:
            sess = read_until(ws, {"session"}, seen)
            assert sess["audio_gate"]["enabled"] is True and sess["audio_gate"]["hangover_ms"] >= 800
            ws.send_text(json.dumps({"type": "audio_meter", "captured_ms": 60000, "sent_ms": 12000}))
            ws.send_text(json.dumps({"type": "utterance", "text": "माझं नाव सुनीता आहे"}))
            read_until(ws, {"final_transcript"}, seen)
    line = next(r.getMessage() for r in caplog.records if r.getMessage().startswith("stt audio"))
    assert f"record={rid[:8]}" in line and "captured_s=60.0" in line
    assert "सुनीता" not in line  # never any transcript or audio content
