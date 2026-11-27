"""Sarvam drops the stream mid-interview (credits exhausted, network): the interview must not end. The browser is
told to switch to its own speech recognition, and answers keep flowing."""
import asyncio
import json

import pytest

from app import providers
from app.providers import sarvam

from .test_integration import client, login, read_until  # noqa: F401  (fixture re-use)


class DroppingSarvamWS:
    """Accepts the first `ok` audio frames, then behaves like Sarvam after 'Credits exhausted' (close 1003)."""

    def __init__(self, ok: int = 2):
        self.ok = ok
        self.closed = asyncio.Event()

    async def send(self, raw):
        if json.loads(raw).get("event") == "audio_input":
            if self.ok <= 0:
                self.closed.set()
                raise ConnectionError("received 1003 (unsupported data) Credits exhausted")
            self.ok -= 1

    async def close(self):
        self.closed.set()

    def __aiter__(self):
        return self

    async def __anext__(self):
        await self.closed.wait()
        raise StopAsyncIteration


@pytest.fixture()
def sarvam_stt(monkeypatch):
    import websockets

    async def connect(*a, **k):
        return DroppingSarvamWS()

    monkeypatch.setattr(websockets, "connect", connect)
    monkeypatch.setattr(providers, "stt_status",
                        lambda: {"requested": "sarvam", "active": "sarvam", "warning": None})
    real = providers.make_stt
    monkeypatch.setattr(providers, "make_stt",
                        lambda active=None: sarvam.SarvamSTT("k") if (active or "sarvam") == "sarvam" else real(active))


def test_stream_dropped_mid_interview_falls_back_instead_of_ending_the_session(client, sarvam_stt):  # noqa: F811
    token = login(client)
    rid = client.post("/api/sessions", json={"lang": "mr"}, headers={"Authorization": f"Bearer {token}"}).json()["record_id"]
    seen: list[dict] = []
    with client.websocket_connect(f"/ws/session/{rid}?token={token}&lang=mr&conv=auto&mode=manual") as ws:
        read_until(ws, {"awaiting"}, seen)
        for _ in range(6):  # 600 ms of audio: Sarvam accepts 200 ms, then the stream dies
            ws.send_bytes(b"\0" * 3200)
        err = read_until(ws, {"stt_error"}, seen)
        assert err["fallback"] == "browser"
        for _ in range(4):  # audio still arriving before the browser switches: silently dropped
            ws.send_bytes(b"\0" * 3200)
        # the browser now recognises speech itself; the interview carries on
        ws.send_text(json.dumps({"type": "browser_transcript", "text": "तुमचे वय किती?", "final": True, "confidence": 0.9}))
        ws.send_text(json.dumps({"type": "browser_transcript", "text": "माझं वय बावन्न वर्षे आहे", "final": True,
                                 "confidence": 0.9}))
        ans = read_until(ws, {"answer_extracted"}, seen)
        assert ans["field_id"] == "age" and ans["value"] == 52
    assert not any(e["type"] == "error" for e in seen)  # never "Session error"
    assert sum(e["type"] == "stt_error" for e in seen) == 1  # reported once
