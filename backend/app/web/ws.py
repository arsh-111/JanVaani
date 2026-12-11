"""The live interview over a WebSocket."""
from __future__ import annotations

import asyncio
import logging
import json
import os
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool

from .common import audit_line
from .. import audiogate, providers
from ..auth import user_from_token
from ..config import settings
from ..errors import DomainError
from ..services.live import LIVE, SESSIONS
from ..services.records import load_record
from ..session import InterviewSession

router = APIRouter()
log = logging.getLogger("JanVaani")


@router.websocket("/ws/session/{record_id}")
async def ws_session(ws: WebSocket, record_id: str, token: str = "", lang: str = "mr", conv: str = "auto",
                     mode: str = "manual", resume: str = "") -> None:
    await ws.accept()
    if not token:  # the browser authenticates with a first {"type": "auth"} message: no token in URLs or logs
        try:
            first = await asyncio.wait_for(ws.receive_text(), timeout=float(os.environ.get("WS_AUTH_TIMEOUT_S", "10")))
            data = json.loads(first)
            token = str(data.get("token") or "") if data.get("type") == "auth" else ""
        except Exception:  # noqa: BLE001  timeout, binary frame, bad JSON, disconnect
            token = ""
    user = await run_in_threadpool(user_from_token, token)
    if not user:
        await ws.send_json({"type": "error", "message": "Not logged in"})
        await ws.close(code=4401)
        return
    try:
        rec, form = await run_in_threadpool(load_record, record_id, user)
    except DomainError as e:
        await ws.send_json({"type": "error", "message": e.detail})
        await ws.close(code=4403)
        return
    if rec.locked:
        await ws.send_json({"type": "error", "message": "Record already submitted"})
        await ws.close()
        return

    send_lock = asyncio.Lock()

    async def emit(event: dict[str, Any]) -> None:
        async with send_lock:
            try:
                await ws.send_json(event)
            except Exception:
                pass

    status = providers.stt_status()
    stt = providers.make_stt(status["active"])
    # The constructor reads the record: in a worker thread (it keeps this task's form scope)
    sess = await run_in_threadpool(InterviewSession, record_id, user, emit, stt, providers.make_llm(), lang, conv, mode,
                                   form)
    SESSIONS[record_id] = sess
    LIVE[record_id] = LIVE.get(record_id, 0) + 1
    await emit({"type": "session", "record_id": record_id, "stt": status, "llm": providers.llm_status(),
                "tts": providers.tts_status(), "mock": settings.mock, "audio_gate": audiogate.config()})
    if status["warning"]:
        await emit({"type": "provider_warning", "message": status["warning"]})
    try:
        await stt.start(sess.stt_language(), sess.on_stt)
    except Exception as e:  # real STT unreachable -> tell the browser to use its own STT, then manual entry
        log.warning("STT start failed: %s", e)
        await emit({"type": "stt_error", "message": f"{stt.name} STT unavailable ({type(e).__name__}); "
                                                     "falling back to browser speech recognition", "fallback": "browser"})
        stt = providers.make_stt("browser")
        sess.stt = stt
        await stt.start(sess.stt_language(), sess.on_stt)
    if resume == "1":  # reconnecting to continue an interview that was stopped for review
        await sess.resume()
    await sess.start()
    meter = audiogate.Meter(record_id)

    try:
        while True:
            msg = await ws.receive()
            stt = sess.stt  # the session may have reconnected STT in a new language
            if msg.get("type") == "websocket.disconnect":
                break
            if msg.get("bytes") is not None:
                if stt.accepts_audio:
                    meter.add_audio(len(msg["bytes"]))
                    try:
                        await stt.send_audio(msg["bytes"])
                    except Exception as e:  # a provider failure must never end the interview
                        if not getattr(sess, "_stt_failed", False):
                            log.warning("stt send failed (%s); switching the browser to its own recognition",
                                        type(e).__name__)
                            await sess.on_stt({"kind": "error", "text": type(e).__name__, "provider": stt.name})
                continue
            data = json.loads(msg.get("text") or "{}")
            kind = data.get("type")
            if kind in ("utterance", "browser_transcript"):
                if kind == "browser_transcript" and stt.name != "browser":
                    stt = providers.make_stt("browser")  # client fell back to Web Speech
                    sess.stt = stt
                    await stt.start(sess.stt_language(), sess.on_stt)
                await stt.send_text(data.get("text", ""), data.get("confidence"), data.get("final", True))
            elif kind == "speech_end":
                await stt.speech_end()
            elif kind == "manual":
                await sess.manual(data["field_id"], data.get("value"))
            elif kind == "skip":
                await sess.skip(data["field_id"])
            elif kind == "goto":
                await sess.goto(data["field_id"])
            elif kind in ("conv_lang", "lang"):  # conversation language: auto | mr | hi | en
                await sess.set_conv_mode(data.get("mode") or data.get("lang", "auto"))
            elif kind == "mode":  # manual (listen to ASHA <-> family) | auto (JanVaani asks)
                await sess.set_interview_mode(data.get("mode", "manual"))
            elif kind == "relabel":  # ASHA corrects who said an utterance
                await sess.relabel(int(data["transcript_id"]), data.get("speaker", "family"))
            elif kind == "pause":  # Stop pressed: freeze immediately (the dialog then offers Review now / Continue)
                await sess.pause()
            elif kind == "unpause":  # Continue
                await sess.unpause()
            elif kind == "resume":  # Resume after Stop / review: continue where the interview stopped
                if await sess.resume():
                    await sess.start()
            elif kind == "finish":  # Stop: {"force": true} = "Review now" (mark unanswered for review, no re-asks)
                await sess.finish(force=bool(data.get("force")))
            elif kind == "ping":
                await emit({"type": "pong"})
            elif kind == "audio_meter":  # seconds captured vs sent by the browser's silence filter (no content)
                meter.add_report(data)
    except WebSocketDisconnect:
        pass
    except Exception as e:
        log.exception("session error")
        await emit({"type": "error", "message": f"Session error: {type(e).__name__}"})
    finally:
        left = LIVE.get(record_id, 1) - 1
        if left > 0:
            LIVE[record_id] = left
        else:
            LIVE.pop(record_id, None)
        meter.log()
        ending = asyncio.ensure_future(end_session(sess, user.id))
        try:
            await asyncio.shield(ending)  # the state is saved even when this task is cancelled (server shutdown)
        except asyncio.CancelledError:
            if not ending.done():  # the event loop is going away: keep the latest state now, blocking once
                sess.repo.save(sess._snapshot())
                forget_session(sess)
            raise


def forget_session(sess: InterviewSession) -> None:
    if SESSIONS.get(sess.record_id) is sess:  # a reconnect may already have put a newer session here
        SESSIONS.pop(sess.record_id, None)


async def end_session(sess: InterviewSession, user_id: int) -> None:
    """A connection ended: stop speech, let pending AI clean-ups finish, save, forget the session, audit."""
    try:
        await sess.stt.stop()
        await sess.close()
    finally:
        forget_session(sess)
    await run_in_threadpool(audit_line, "save", user_id, sess.record_id, phase=sess.phase)
