"""Health, the questionnaire for a screen, phrases, speech status, spoken questions, CSP reports."""
from __future__ import annotations

import json
import logging
import time
from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import Response

from .. import bodylimit, providers, speechstatus, ttscache
from ..auth import current_user, require_role, user_from_token
from ..config import settings
from ..db import User, get_db
from ..forms import FORMS_DIR, LANGS, default_form, form_scope, get_form as form_at, phrases, public_form, registry
from ..services.records import load_record

router = APIRouter()


@router.get("/api/health")
def health() -> dict[str, Any]:
    stt, llm, tts = providers.stt_status(), providers.llm_status(), providers.tts_status()
    warnings = [w for w in (stt["warning"], llm["warning"], tts["warning"]) if w]
    return {"status": "ok", "ai_mode": settings.ai_mode, "mock": settings.mock, "stt": stt, "llm": llm, "tts": tts,
            "warnings": warnings, "languages": list(LANGS),
            "keys_set": {"SARVAM_API_KEY": bool(settings.sarvam_api_key), "WISPR_API_KEY": bool(settings.wispr_api_key),
                         "LLM_API_KEY": bool(settings.llm_api_key)}}


@router.get("/api/form")
def get_form(form_id: str | None = None, version: int | None = None, record_id: str | None = None,
             authorization: str | None = Header(default=None)) -> dict[str, Any]:
    """The questionnaire an interview screen shows: a record's own version (record_id, login needed), a published
    form (its latest version, or a given one) or, without parameters, the default form."""
    if record_id:
        user = user_from_token((authorization or "").removeprefix("Bearer ").strip())
        if not user:
            raise HTTPException(status_code=401, detail="Not logged in")
        _, form = load_record(record_id, user)
        return public_form(form)
    if form_id:
        with get_db() as db:
            try:
                v = registry.get_version(db, form_id, version) if version else registry.latest_published(db, form_id)
            except registry.RegistryError:
                v = None
            if v is None or v.status == "draft":
                raise HTTPException(status_code=404, detail="No published form with that id")
            return public_form(form_at(registry.dir_of(v)))
    return public_form(default_form())


@router.get("/api/i18n/{lang}")
def get_phrases(lang: str) -> dict[str, str]:
    return phrases(lang)


@router.get("/api/mock/fixtures")
def mock_fixtures() -> dict[str, Any]:
    return json.loads((FORMS_DIR / "mock_fixtures.json").read_text(encoding="utf-8"))


@router.get("/api/tts")
async def tts(text: str, lang: str = "mr", record_id: str | None = None, if_none_match: str | None = Header(default=None),
              user: User = Depends(current_user)) -> Response:
    """Spoken question audio (logged-in users only). Fixed questionnaire sentences come from the pre-generated
    cache (see ttscache); anything else is synthesised live and never stored. `record_id`: the interview's own
    form decides which sentences are fixed (another form's questions are cached as well)."""
    if providers.tts_status()["active"] != "sarvam":
        raise HTTPException(status_code=404, detail="Server TTS not enabled; use browser speechSynthesis")
    form = load_record(record_id, user)[1] if record_id else default_form()
    with form_scope(form):  # which sentences are fixed follows the interview's own form
        fixed = ttscache.enabled() and ttscache.is_fixed(text, lang)
    key = ttscache.cache_key(text, lang) if fixed else None
    if key and if_none_match and if_none_match.strip('W/"') == key:
        return Response(status_code=304, headers={"ETag": f'"{key}"', "Cache-Control": "private, no-cache"})
    try:
        audio, status, key = await ttscache.speech(text, lang, providers.make_tts())
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"TTS failed: {type(e).__name__}")
    if not audio:
        raise HTTPException(status_code=502, detail="TTS returned no audio")
    # fixed sentences: the browser may keep them (private) and revalidate by hash; live speech is never cached
    headers = ({"ETag": f'"{key}"', "Cache-Control": "private, no-cache", "X-TTS-Cache": status} if key
               else {"Cache-Control": "no-store", "X-TTS-Cache": status})
    return Response(audio, media_type="audio/wav", headers=headers)


_csp_log = logging.getLogger("JanVaani.csp")


_csp_seen: dict[str, float] = {}


def _origin_only(uri: Any) -> str:
    """'https://x.y/path?token=..' -> 'https://x.y'; keywords like 'inline' / 'eval' stay as they are."""
    u = str(uri or "")[:300]
    if "://" not in u:
        return u.split("?")[0][:40]
    scheme, rest = u.split("://", 1)
    return f"{scheme}://{rest.split('/')[0].split('?')[0]}"


@router.get("/api/status/speech")
def speech_status(user: User = Depends(require_role("supervisor"))) -> dict[str, Any]:
    """Supervisor screen: is speech recognition / the spoken voice working (e.g. Sarvam out of credits)?"""
    return speechstatus.snapshot({"stt": providers.stt_status()["active"] == "sarvam",
                                  "tts": providers.tts_status()["active"] == "sarvam"})


@router.post("/api/csp-report", status_code=204)
async def csp_report(request: Request) -> Response:
    """Content-Security-Policy violation reports from the browser. Logged without paths, queries (tokens) or
    sample code; identical reports are logged at most once a minute."""
    try:
        body = await bodylimit.read_body(request, 16_384)
    except HTTPException:
        return Response(status_code=413)
    try:
        data = json.loads(body or b"{}")
    except ValueError:
        return Response(status_code=204)
    reports = data if isinstance(data, list) else [data]
    for item in reports[:10]:
        r = item.get("csp-report") or item.get("body") or item if isinstance(item, dict) else {}
        directive = str(r.get("effective-directive") or r.get("effectiveDirective") or r.get("violated-directive") or "?")[:60]
        blocked = _origin_only(r.get("blocked-uri") or r.get("blockedURL"))
        page = urlparse(str(r.get("document-uri") or r.get("documentURL") or "")).path[:80]
        key = f"{directive}|{blocked}|{page}"
        now = time.time()
        if now - _csp_seen.get(key, 0) > 60:
            _csp_seen[key] = now
            _csp_log.warning("csp violation directive=%s blocked=%s page=%s disposition=%s", directive, blocked, page,
                             str(r.get("disposition") or "")[:12])
    return Response(status_code=204)
