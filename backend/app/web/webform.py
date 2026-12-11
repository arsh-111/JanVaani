"""Browser extension: transcribe a spoken phrase, map it onto the fields of any web form."""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool

from .common import audit_line
from .. import bodylimit, providers, webform
from ..auth import current_user
from ..config import settings
from ..db import User
from ..services.stt_quota import clip_seconds, stt_charge, stt_used

router = APIRouter()
log = logging.getLogger("JanVaani")


MAX_CLIP_BYTES = bodylimit.CLIP_MAX_BYTES


@router.post("/api/webform/transcribe")
async def webform_transcribe(request: Request, lang: str = Query(default="auto", pattern="^(auto|mr|hi|en)$"),
                             user: User = Depends(current_user)) -> dict[str, Any]:
    """A recorded clip (audio/wav) -> text with the server's speech provider. 503 stt_unavailable: no server STT
    configured (mock mode, no key) or the user's daily limit is used up, so the extension uses browser speech instead."""
    if providers.stt_status()["active"] != "sarvam":
        raise HTTPException(status_code=503, detail={"code": "stt_unavailable"})
    wav = await bodylimit.read_body(request, MAX_CLIP_BYTES)
    seconds = clip_seconds(wav) if wav and wav.startswith(b"RIFF") else None
    if seconds is None:
        raise HTTPException(status_code=400, detail={"code": "bad_audio"})
    if stt_used(user) + seconds > settings.webform_stt_daily_seconds:
        # shortcut: two clips sent at the same moment can both pass the check; fine for a cost guard, not exact billing
        log.info("webform stt: daily limit reached for user %s", user.id)
        raise HTTPException(status_code=503, detail={"code": "stt_quota"})  # 503: the extension uses browser speech
    from ..providers.sarvam import transcribe_wav

    started = time.perf_counter()
    text = await transcribe_wav(settings.sarvam_api_key, wav, lang)
    if text is None:
        raise HTTPException(status_code=503, detail={"code": "stt_unavailable"})
    await run_in_threadpool(stt_charge, user.id, seconds)
    log.info("webform stt: %.1f s audio -> %d chars in %d ms", seconds, len(text),  # never the words themselves
             (time.perf_counter() - started) * 1000)
    return {"transcript": text}


@router.post("/api/webform/extract")
async def webform_extract(body: webform.WebFormIn, user: User = Depends(current_user)) -> dict[str, Any]:
    """Map one spoken transcript onto a form discovered on a web page. Nothing is stored except an audit line with
    counts; the page schema lives for this request only."""
    started = time.perf_counter()
    try:
        out = await asyncio.wait_for(webform.extract_form(body, providers.make_llm()), timeout=20)
    except asyncio.TimeoutError:
        out = await webform.extract_form(body, providers.mock.MockLLM())  # AI too slow: rules only
    log.info("webform extract: %d fields, %d filled, ai=%s in %d ms", len(body.fields), len(out["results"]), out["ai"],
             (time.perf_counter() - started) * 1000)
    await run_in_threadpool(audit_line, "webform_extract", user.id, fields=len(body.fields), filled=len(out["results"]),
                            ai=out["ai"])
    return out
