"""Pre-generated audio for the fixed questionnaire (cost): each fixed spoken sentence is synthesised once per
language/voice and reused, instead of calling Sarvam TTS every time a question is asked.

Only exact matches of an allowlist built from the loaded questionnaire are cached: each question, its spoken
lead-in variants (greeting, connectors, "let's continue in Hindi"), the fixed re-asks (missing / invalid / low
confidence + question), the manual-entry prompt and the browser's fixed "could not hear" line. Anything else
(answers, values, names, re-asks with details, clarifications) is synthesised live and never stored or shared.

Key = sha256(text, language, model, voice settings, audio format): new wording (a new official PDF), another
language or other voice settings give new keys, so stale audio is never played.
Switch: TTS_CACHE_ENABLED=true|false (default true). Directory: TTS_CACHE_DIR (default <data>/tts-cache).
Warm-up (optional, real Sarvam key): python -m app.ttscache warm [mr,hi,en]"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import sys
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Any, Protocol

from .forms import I18N_DIR, LANGS, askable, form_key, load_form, phrase, store_dir

log = logging.getLogger("JanVaani.tts")
FORMAT = "wav"
FIXED_REASKS = ("reask_missing", "reask_invalid", "reask_low_confidence")  # no {detail}: same words every time
STATS = {"hit": 0, "miss": 0, "live": 0, "chars_sent": 0}


def enabled() -> bool:
    return os.environ.get("TTS_CACHE_ENABLED", "true").strip().lower() not in ("0", "false", "no", "off")


# ------------------------------------------------------------------ storage (swap for object storage later)
class AudioStore(Protocol):
    def get(self, key: str) -> bytes | None: ...
    def put(self, key: str, data: bytes) -> None: ...


class FileStore:
    """<dir>/<ab>/<key>.wav, written atomically, with an in-memory index of what exists."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.index: set[str] | None = None

    def _path(self, key: str) -> Path:
        return self.root / key[:2] / f"{key}.{FORMAT}"

    def _load_index(self) -> set[str]:
        if self.index is None:
            self.index = {p.stem for p in self.root.glob(f"*/*.{FORMAT}")} if self.root.exists() else set()
        return self.index

    def get(self, key: str) -> bytes | None:
        if key not in self._load_index():
            return None
        try:
            return self._path(key).read_bytes()
        except OSError:
            self._load_index().discard(key)
            return None

    def put(self, key: str, data: bytes) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".part")
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
        self._load_index().add(key)


def cache_dir() -> Path:
    return Path(os.environ.get("TTS_CACHE_DIR") or store_dir().parent / "tts-cache")


_store: AudioStore | None = None
_locks: dict[str, asyncio.Lock] = {}


def store() -> AudioStore:
    global _store
    if _store is None or (isinstance(_store, FileStore) and _store.root != cache_dir()):
        _store = FileStore(cache_dir())
    return _store


# ------------------------------------------------------------------ what may be cached
def allowed_texts(lang: str) -> frozenset[str]:
    """Every fixed sentence JanVaani can speak in `lang` for the questionnaire in scope."""
    return _allowed_texts(form_key(), lang)


@lru_cache(maxsize=64)
def _allowed_texts(key: str, lang: str) -> frozenset[str]:
    out: set[str] = set()
    leads = [phrase(lang, "lead_first"), phrase(lang, "lead_switch"),
             *[x for x in phrase(lang, "lead_next").split("|") if x]]
    for f in load_form()["fields"]:
        if not askable(f) or lang not in f.get("prompts", {}):
            continue
        q = f["prompts"][lang]
        out.add(q)
        out.update(f"{lead} {q}".strip() for lead in leads)
        out.update(phrase(lang, key, question=q) for key in FIXED_REASKS)
    out.add(phrase(lang, "manual_entry"))
    try:
        out.update(json.loads((I18N_DIR / "spoken_static.json").read_text(encoding="utf-8")).get(lang, []))
    except (OSError, ValueError):
        pass
    return frozenset(out)


def is_fixed(text: str, lang: str) -> bool:
    return lang in LANGS and text in allowed_texts(lang)


def cache_key(text: str, lang: str) -> str:
    from .providers.sarvam import voice_for  # the exact voice/model/settings used for synthesis

    spec = {"text": text, "lang": lang, "model": os.environ.get("SARVAM_TTS_MODEL", "bulbul:v3"),
            "voice": voice_for(lang), "format": FORMAT, "v": 1}
    return hashlib.sha256(json.dumps(spec, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


# ------------------------------------------------------------------ serve
async def speech(text: str, lang: str, tts: Any) -> tuple[bytes | None, str, str | None]:
    """Audio for `text`: (audio, "hit"|"miss"|"live", cache key or None). A cache problem never stops speech:
    it falls back to live synthesis (and logs a warning)."""
    if not (enabled() and is_fixed(text, lang)):
        return await _live(text, lang, tts), "live", None
    key = cache_key(text, lang)
    audio = _read(key)
    if audio:
        _count("hit", 0)
        return audio, "hit", key
    lock = _locks.setdefault(key, asyncio.Lock())  # two requests for a new sentence synthesise it once
    async with lock:
        audio = _read(key)
        if audio:
            _count("hit", 0)
            return audio, "hit", key
        audio = await tts.synthesize(text, lang)
        _count("miss", len(text))
        if audio:
            try:
                store().put(key, audio)
            except Exception as e:  # noqa: BLE001
                log.warning("tts cache write failed (%s); audio served live", type(e).__name__)
    _locks.pop(key, None)
    return audio, "miss", key


def _read(key: str) -> bytes | None:
    try:
        return store().get(key)
    except Exception as e:  # noqa: BLE001
        log.warning("tts cache read failed (%s); using live TTS", type(e).__name__)
        return None


async def _live(text: str, lang: str, tts: Any) -> bytes | None:
    audio = await tts.synthesize(text, lang)
    _count("live", len(text))
    return audio


def _count(kind: str, chars: int) -> None:
    STATS[kind] += 1
    STATS["chars_sent"] += chars
    log.info("tts %s chars_sent=%s totals hit=%s miss=%s live=%s chars_sent=%s", kind, chars,
             STATS["hit"], STATS["miss"], STATS["live"], STATS["chars_sent"])


# ------------------------------------------------------------------ warm-up command
async def warm(langs: list[str]) -> dict[str, int]:
    from . import providers

    if providers.tts_status()["active"] != "sarvam":
        raise SystemExit("Server TTS is not Sarvam (set TTS_PROVIDER=sarvam and SARVAM_API_KEY): nothing to warm.")
    tts = providers.make_tts()
    done = {"cached": 0, "synthesised": 0, "failed": 0}
    for lang in langs:
        for text in sorted(allowed_texts(lang)):
            if _read(cache_key(text, lang)):
                done["cached"] += 1
                continue
            try:
                _, status, _ = await speech(text, lang, tts)
                done["synthesised" if status == "miss" else "cached"] += 1
            except Exception as e:  # noqa: BLE001  one failure never stops the warm-up
                done["failed"] += 1
                log.warning("warm-up: synthesis failed for one %s sentence (%s)", lang, type(e).__name__)
    return done


async def warm_prompts(langs: list[str]) -> dict[str, int]:
    """Publish-time warm-up: each question's plain wording once per language (a household block: member 1 only).
    Lead-ins and re-ask variants are cached the first time they are actually spoken, so a form costs one synthesis
    per sentence ever, never one per interview."""
    from . import providers

    tts = providers.make_tts()
    done = {"cached": 0, "synthesised": 0, "failed": 0}
    for lang in langs:
        for f in load_form()["fields"]:
            text = (f.get("prompts") or {}).get(lang)
            if not text or not askable(f) or f.get("member", 1) != 1:
                continue
            if _read(cache_key(text, lang)):
                done["cached"] += 1
                continue
            try:
                _, status, _ = await speech(text, lang, tts)
                done["synthesised" if status == "miss" else "cached"] += 1
            except Exception as e:  # noqa: BLE001
                done["failed"] += 1
                log.warning("warm-up: synthesis failed for one %s sentence (%s)", lang, type(e).__name__)
    return done


def warm_in_background(form_dir: Path) -> bool:
    """After publishing: warm the new version's questions in a background thread, only when the server voice is
    Sarvam, the cache is on and TTS_WARM_ON_PUBLISH is not false. Returns whether a warm-up was started."""
    import os
    import threading

    from . import providers
    from .forms import form_scope

    if not enabled() or os.environ.get("TTS_WARM_ON_PUBLISH", "true").lower() in ("false", "0", "off")             or providers.tts_status()["active"] != "sarvam":
        return False

    def run() -> None:
        with form_scope(form_dir):
            log.info("tts warm-up after publish: %s", asyncio.run(warm_prompts(list(LANGS))))

    threading.Thread(target=run, name="tts-warm", daemon=True).start()
    return True


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    if len(sys.argv) < 2 or sys.argv[1] != "warm":
        raise SystemExit("usage: python -m app.ttscache warm [mr,hi,en]")
    langs = sys.argv[2].split(",") if len(sys.argv) > 2 else list(LANGS)
    print(json.dumps(asyncio.run(warm(langs))))
