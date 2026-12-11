"""Interview session state machine.

KEY DESIGN: the questions are known and asked in a fixed order, so mapping text -> field is driven by conversation
state. The session keeps `pointer` (current_question_id). Every FINAL transcript received while the pointer is on Q is
the answer candidate for Q. Extraction turns it into a typed value for Q only (rules first, LLM only if unsure),
Pydantic validates it, and on failure we re-ask (TTS in the browser). "next"/"पुढचा"/"अगला" or an accepted answer
advances the pointer. If the ASHA worker is heard asking a different question, the pointer jumps there.

Phases: asking -> (reask | clarify | manual) -> asking ... -> review -> submitted

Two interview modes:
  * "manual" (listen): the ASHA asks, the family answers, JanVaani only listens. Each utterance is classified as
    ASHA question / family answer / filler (dialogue.py). A recognised question moves the pointer to that field;
    the next family answer is mapped there. Problems become silent hints for the ASHA (no TTS interruptions).
  * "auto" (ask): JanVaani asks each question aloud (TTS in the browser) and treats the reply as the answer.
"""
from __future__ import annotations

import asyncio
import copy
import difflib
import logging
import os
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

from . import burst, extraction, scoring
from .db import User
from .repository import ExtractionRow, LoadedRecord, OrderedWriter, RecordRepository, RecordSnapshot
from .dialogue import classify, split_turns, topic_scores
from .extraction import CONF_AI, CONF_REJECT
from .langdetect import detect, label as lang_label
from .forms.groups import current_member, resolve_member
from .forms import (COMPUTED, DONE_STATUSES, LANGS, FormSpec, applicable_fields, applies, apply_rules, current_form,
                    get_form, phrase, prefill_values, spoken)
from .config import settings
from .providers.base import LLMProvider, STTProvider
from .providers.mock import MockLLM
from .textnorm import normalize
from .validation import ValidationIssue, apply_field_effects, validate_field, validate_record, warnings_for

log = logging.getLogger("JanVaani.session")
Emit = Callable[[dict[str, Any]], Awaitable[None]]

MAX_REASKS = 3  # per field, then manual entry
MAX_CLARIFY = 2  # per field, then needs review
CONF_GREEN = 0.80
QUESTION_MATCH = 0.72  # fuzzy ratio for "the ASHA just asked question X"
SWITCH_AFTER = 2  # auto mode: switch conversation language after 2 consecutive family utterances in a new language
STRONG_SWITCH = 3  # ...or at once if a single utterance has >= 3 marker words of that language
CONV_MODES = ("auto", *LANGS)
INTERVIEW_MODES = ("manual", "auto")  # manual = listen to ASHA <-> family; auto = JanVaani asks aloud


def _cmd_words(kind: str, form: FormSpec | None = None) -> list[list[str]]:
    cmds = current_form(form).get("commands", {}).get(kind, {})
    return [normalize(w).split() for lang in LANGS for w in cmds.get(lang, [])]


def is_command(text: str, kind: str, form: FormSpec | None = None) -> bool:
    toks = normalize(text).split()
    return any(toks == w or (len(toks) <= len(w) + 1 and toks[:len(w)] == w) for w in _cmd_words(kind, form))


def match_question(text: str, form: FormSpec | None = None) -> tuple[str | None, float]:
    """Best fuzzy match of an utterance against all question prompts (any language)."""
    norm = normalize(text)
    if len(norm) < 10:
        return None, 0.0
    best, best_r = None, 0.0
    for f in current_form(form)["fields"]:
        if not spoken(f):
            continue
        for lang in LANGS:
            r = difflib.SequenceMatcher(None, norm, normalize(f["prompts"][lang])).ratio()
            if r > best_r:
                best, best_r = f["id"], r
    return best, best_r


def display_value(f: dict[str, Any], value: Any, lang: str) -> str:
    if value is None:
        return ""
    if (f.get("sensitive") or f["type"] == "identifier") and isinstance(value, str) and len(value) > 4:
        return "XXXX-XXXX-" + value[-4:]
    opts = {o["value"]: o["label"].get(lang) or o["label"]["en"] for o in f.get("options", [])}
    if isinstance(value, list):
        return ", ".join(opts.get(v, str(v)) for v in value)
    return opts.get(value, str(value))


class InterviewSession:
    def __init__(self, record_id: str, user: User, emit: Emit, stt: STTProvider, llm: LLMProvider | None = None,
                 lang: str = "mr", conv_mode: str = "auto", mode: str = "manual", form: FormSpec | None = None) -> None:
        self.record_id = record_id
        self.user = user
        self._emit_raw = emit
        self.paused = False  # Stop was pressed: nothing is heard, asked or advanced until unpause / review
        self.stt = stt
        self.llm = llm or MockLLM()
        self.lang = lang if lang in LANGS else "mr"  # active conversation language (prompts, TTS re-asks, STT)
        self.conv_mode = conv_mode if conv_mode in CONV_MODES else "auto"  # "auto" follows the respondent
        self._pending_lang: tuple[str | None, int] = (None, 0)
        self._spoken_n = 0  # questions JanVaani has read out (auto mode): picks the greeting / lead-in
        self._switch_note = False  # say "let's continue in <language>" before the next spoken question
        self.mode = mode if mode in INTERVIEW_MODES else "manual"
        self.answers: dict[str, Any] = {}
        self.meta: dict[str, dict[str, Any]] = {}
        self.flags: list[str] = []
        self.pointer: str | None = None
        self.phase = "asking"
        self._turn_revision = 0  # Invalidates pending burst results when interview controls move on.
        self.low_conf_streak = 0
        self.last_transcript_id: int | None = None
        self._bg: set[asyncio.Task] = set()  # background AI clean-ups (kept referenced until done)
        self.repo = RecordRepository(record_id)
        self.writer = OrderedWriter()  # this interview's database writes, in order, off the event loop
        self.form: FormSpec = form  # type: ignore[assignment]  # set by _load: the record's own form version
        self._load()

    # Prompts that move the interview on. While paused they are held back; unpause() asks the open question again.
    _HELD_WHEN_PAUSED = {"question", "reask", "manual_entry", "awaiting"}

    async def emit(self, event: dict[str, Any]) -> None:
        if self.paused and event.get("type") in self._HELD_WHEN_PAUSED:
            return
        # Writes first: the browser may read the record back (PDF, review) as soon as it hears an event.
        await self.writer.flush()
        await self._emit_raw(event)

    async def pause(self) -> None:
        """Stop pressed: freeze at once. Speech still arriving from the provider is ignored and no new question is
        asked; answers already saved stay. Not persisted: a new connection starts unpaused."""
        self._turn_revision += 1
        self.paused = True
        await self._emit_raw({"type": "paused"})

    async def unpause(self) -> None:
        """'Continue' in the Stop dialog: carry on with the question that was open when Stop was pressed."""
        if not self.paused:
            return
        self.paused = False
        await self.emit({"type": "unpaused"})
        if self.phase in ("review", "submitted"):
            return
        if self.mode == "manual":
            await self.emit(self.question_event(self.pointer, source="asha") if self.pointer else self.awaiting_event())
        elif self.pointer and self.m(self.pointer)["status"] not in DONE_STATUSES:
            await self.emit(self.ask_event(self.pointer))
        else:
            await self.advance()

    # ------------------------------------------------------------ persistence
    def _load(self) -> LoadedRecord:
        rec = self.repo.load()
        if rec is None:
            raise LookupError("record not found")
        if self.form is None:
            self.form = get_form(rec.form_dir)
        self.answers = rec.answers
        self.meta = rec.field_meta
        self.flags = rec.flags
        self.pointer = rec.state.get("pointer")
        self.phase = rec.state.get("phase", "asking")
        if rec.language:
            self.lang = rec.language
        self.conv_mode = rec.state.get("conv_mode", self.conv_mode)
        self.mode = rec.state.get("mode", self.mode)
        return rec

    def _snapshot(self, answers: burst.Answers | None = None, meta: burst.FieldMeta | None = None,
                  flags: list[str] | None = None) -> RecordSnapshot:
        """The record as it should be stored now (deep copies: the write runs a moment later in a worker thread)."""
        return RecordSnapshot(answers=copy.deepcopy(dict(self.answers if answers is None else answers)),
                              field_meta=copy.deepcopy(dict(self.meta if meta is None else meta)),
                              flags=list(self.flags if flags is None else flags),
                              state={"pointer": self.pointer, "phase": self.phase, "conv_mode": self.conv_mode,
                                     "mode": self.mode},
                              language=self.lang, phase=self.phase)

    def save(self) -> None:
        """Queue a write of the interview's state (skipped by the repository once the record is submitted)."""
        self.writer.submit(self.repo.save, self._snapshot())

    async def close(self) -> None:
        """The connection ended: let AI clean-ups already running finish (each is bounded by its own timeout), then
        save. Without the wait, a late clean-up could write this session's answers over an edit made after it ended."""
        if self._bg:
            await asyncio.wait(set(self._bg), timeout=settings.ai_refine_timeout_s + 1)
            for task in list(self._bg):
                task.cancel()
        self.save()
        await self.writer.flush()

    def for_member(self, fid: str | None) -> str | None:
        """Speech matched a household-block question (matched on member 1's copy): the member being interviewed."""
        if not fid:
            return fid
        form = self.form
        member = current_member(form, self.pointer, lambda x: self.m(x)["status"] in DONE_STATUSES,
                                lambda f: applies(f, self.answers))
        return resolve_member(form, fid, member)

    def m(self, fid: str) -> dict[str, Any]:
        return self.meta.setdefault(fid, {"status": "pending", "attempts": 0, "clarifications": 0})

    def flag(self, name: str) -> None:
        if name not in self.flags:
            self.flags.append(name)

    # ------------------------------------------------------------ progress / pointer
    def progress(self) -> dict[str, Any]:
        app = applicable_fields(self.answers, self.form)
        answered = sum(1 for f in app if self.m(f["id"])["status"] in DONE_STATUSES)
        total = len(app)
        return {"type": "progress", "answered": answered, "total": total, "remaining": total - answered,
                "percent": round(100 * answered / total) if total else 0}

    def next_field(self, after: str | None = None) -> str | None:
        app = [f["id"] for f in applicable_fields(self.answers, self.form) if spoken(f)]  # never the interviewer's own
        start = app.index(after) + 1 if after in app else 0
        for fid in app[start:] + app[:start]:
            if self.m(fid)["status"] not in DONE_STATUSES | {"needs_review", "manual_pending", "skipped_by_worker"}:
                return fid
        return None

    def spoken(self, fid: str, reask: bool = False) -> dict[str, str]:
        """How JanVaani says a question aloud (auto mode): the form wording with a natural lead-in in each language
        (a greeting first, then varied connectors such as "बरं." / "अच्छा जी।" / "Alright, next one."), and a short
        "let's continue in <language>" after a language switch. The screen and the form keep the plain wording."""
        f = self.form["by_id"][fid]
        out = {}
        for lang in LANGS:
            if self._switch_note:
                lead = phrase(lang, "lead_switch")
            elif reask:
                lead = ""
            elif self._spoken_n == 0:
                lead = phrase(lang, "lead_first")
            else:
                leads = [x for x in phrase(lang, "lead_next").split("|") if x]
                lead = leads[(self._spoken_n - 1) % len(leads)] if leads else ""
            out[lang] = f"{lead} {f['prompts'][lang]}".strip()
        return out

    def ask_event(self, fid: str, reask: bool = False) -> dict[str, Any]:
        """A question JanVaani itself is about to ask aloud (auto mode): the question event plus its spoken text."""
        ev = self.question_event(fid, reask=reask)
        if ev["source"] == "JanVaani":
            ev["spoken"] = self.spoken(fid, reask)
            self._spoken_n += 1
            self._switch_note = False
        return ev

    def question_event(self, fid: str, reask: bool = False, source: str | None = None) -> dict[str, Any]:
        f = self.form["by_id"][fid]
        app = [x["id"] for x in applicable_fields(self.answers, self.form)]
        return {"type": "question", "field_id": fid, "section": f["section"], "lang": self.lang,
                "text": f["prompts"][self.lang], "texts": {lang: f["prompts"][lang] for lang in LANGS},
                "label": f["label"][self.lang], "labels": {lang: f["label"][lang] for lang in LANGS},
                "index": app.index(fid) + 1 if fid in app else None,
                "options": [{"value": o["value"], "label": o["label"][self.lang], "labels": dict(o["label"])}
                            for o in f.get("options", [])],
                "field_type": f["type"], "reask": reask, "mode": self.mode,
                # who put this question on the table: JanVaani (auto mode, spoken by TTS), the ASHA (heard in the
                # conversation) or the worker tapping it in the UI
                "source": source or ("JanVaani" if self.mode == "auto" else "worker")}

    def awaiting_event(self) -> dict[str, Any]:
        """Manual mode: no question is open; JanVaani waits for the ASHA's next question (and suggests one)."""
        nxt = self.next_field()
        sug = None
        if nxt:
            f = self.form["by_id"][nxt]
            sug = {"field_id": nxt, "section": f["section"], "labels": dict(f["label"]), "texts": dict(f["prompts"])}
        remaining = [{"field_id": f["id"], "section": f["section"], "labels": dict(f["label"])}
                     for f in applicable_fields(self.answers, self.form)
                     if self.m(f["id"])["status"] not in DONE_STATUSES]
        # per section, in form order: how many of its applicable questions are answered (for the grouped list)
        sections: dict[str, dict[str, Any]] = {}
        for f in applicable_fields(self.answers, self.form):
            c = sections.setdefault(f["section"], {"id": f["section"], "answered": 0, "total": 0})
            c["total"] += 1
            c["answered"] += self.m(f["id"])["status"] in DONE_STATUSES
        return {"type": "awaiting", "mode": self.mode, "suggested": sug, "remaining": remaining,
                "sections": list(sections.values())}

    def stt_language(self) -> str:
        """Language code handed to a server-side STT.

        Default ("pinned"): the active conversation language, even in Auto mode. Live tests showed Sarvam's own
        auto-detect returns Marathi romanised ("Mazha vay 52 varsha aahe", tagged en-IN), while a pinned mr-IN/hi-IN
        session returns clean Devanagari with English words kept in Latin (mode=codemix). JanVaani detects the
        switch from the text itself and reconnects STT in the new language (restart_stt).
        SARVAM_STT_LANGUAGE=auto restores Sarvam's per-utterance auto-detect."""
        if self.conv_mode == "auto" and os.environ.get("SARVAM_STT_LANGUAGE", "pinned").lower() == "auto":
            return "auto"
        return self.lang

    async def restart_stt(self) -> None:
        """Re-open a server-side STT stream in the current language (after an auto switch or the ASHA's choice)."""
        if not self.stt.accepts_audio:
            self.stt.lang = self.lang
            return
        from .providers import make_stt

        old = self.stt
        await old.stop()
        new = make_stt(old.name)
        try:
            await new.start(self.stt_language(), self.on_stt)
            self.stt = new
        except Exception as e:  # keep the session alive; browser fallback is offered to the client
            log.warning("STT restart failed: %s", e)
            await self.emit({"type": "stt_error", "message": f"{old.name} STT reconnect failed ({type(e).__name__}); "
                             "switching to browser speech recognition", "fallback": "browser"})

    def language_event(self, switched: bool = False, previous: str | None = None,
                       detected: dict[str, Any] | None = None) -> dict[str, Any]:
        return {"type": "language", "active": self.lang, "mode": self.conv_mode, "switched": switched,
                "previous": previous, "detected": detected}

    async def observe_language(self, det: dict[str, Any]) -> None:
        """Auto mode: follow the respondent when they keep speaking another language. Hysteresis stops a single
        'no' or 'OK' from flipping a Marathi interview to English."""
        lang = det.get("lang")
        if self.conv_mode != "auto" or not lang:
            return
        if lang == self.lang:
            self._pending_lang = (None, 0)
            return
        prev_lang, n = self._pending_lang
        n = n + 1 if prev_lang == lang else 1
        self._pending_lang = (lang, n)
        if n >= SWITCH_AFTER or det.get("counts", {}).get(lang, 0) >= STRONG_SWITCH:
            previous, self.lang = self.lang, lang
            self._pending_lang = (None, 0)
            self.save()
            await self.emit(self.language_event(True, previous, det))
            self._switch_note = True  # the next question starts with "let's continue in <language>"
            self._restart_pending = True  # reconnect STT in the new language once this answer is handled

    async def start(self) -> None:
        if not self.meta:  # fresh record: prefill general info from the logged-in ASHA's profile
            for fid, val in prefill_values({"name": self.user.profile.get("name", self.user.full_name),
                                            **(self.user.profile or {})}, self.form).items():
                self.answers[fid] = val
                self.meta[fid] = {"status": "prefilled", "attempts": 0, "clarifications": 0, "confidence": 1.0,
                                  "method": "prefill"}
        await self.emit({"type": "state", "record_id": self.record_id, "lang": self.lang, "phase": self.phase,
                         "answers": self.public_answers(), "field_meta": self.meta, "flags": self.flags})
        await self.emit(self.language_event())
        await self.emit(self.progress())
        if self.phase == "review":
            await self.finish()
            return
        await self.emit({"type": "mode", "mode": self.mode})
        if self.mode == "manual":
            if self.pointer and self.m(self.pointer)["status"] in DONE_STATUSES:
                self.pointer = None
            self.save()
            if self.next_field() is None:
                await self.finish()
            elif self.pointer:
                await self.emit(self.question_event(self.pointer, source="asha"))
            else:
                await self.emit(self.awaiting_event())
            return
        if not self.pointer or self.m(self.pointer)["status"] in DONE_STATUSES:
            self.pointer = self.next_field()
        self.save()
        if self.pointer:
            await self.emit(self.ask_event(self.pointer))
        else:
            await self.finish()

    async def goto(self, fid: str, source: str = "worker") -> None:
        f = self.form["by_id"].get(fid)
        if not f or not spoken(f) or not applies(f, self.answers):
            return
        self._turn_revision += 1
        self.pointer = fid
        self.phase = "asking"
        self.save()
        await self.emit(self.question_event(fid, source=source))

    async def advance(self, *, pdf_already_updated: bool = False) -> None:
        self._turn_revision += 1
        if self.mode == "manual":  # the ASHA decides what to ask next; JanVaani only suggests
            self.pointer = None
            self.phase = "asking"
            self.save()
            if self.next_field() is None:
                await self.finish(pdf_already_updated=pdf_already_updated)
            else:
                await self.emit(self.awaiting_event())
            return
        self.pointer = self.next_field(self.pointer)
        self.phase = "asking"
        self.save()
        if self.pointer:
            await self.emit(self.ask_event(self.pointer))
        else:
            await self.finish(pdf_already_updated=pdf_already_updated)

    # ------------------------------------------------------------ STT events
    async def on_stt(self, ev: dict[str, Any]) -> None:
        kind = ev.get("kind")
        if self.paused and kind in ("partial", "final", "speech_start", "speech_end"):
            return  # Stop pressed: speech still in flight from the provider is not used
        if kind == "partial":
            await self.emit({"type": "partial_transcript", "text": ev["text"], "field_id": self.pointer})
        elif kind == "final":
            await self.handle_final(ev.get("text", ""), float(ev.get("confidence", 1.0)), ev.get("provider", "mock"),
                                    ev.get("language"))
        elif kind == "error":
            # Provider down / bad key: tell the browser to switch to Web Speech (then manual entry if that fails).
            if not getattr(self, "_stt_failed", False):
                self._stt_failed = True
                await self.emit({"type": "stt_error", "message": f"{ev.get('provider', 'STT')}: {ev.get('text', 'error')}. "
                                 "Switching to browser speech recognition.", "fallback": "browser"})
        elif kind in ("speech_start", "speech_end"):
            await self.emit({"type": kind})

    async def handle_final(self, text: str, confidence: float, provider: str = "mock",
                           stt_lang: str | None = None) -> None:
        self._restart_pending = False
        try:
            await self._handle_final(text, confidence, provider, stt_lang)
        finally:
            if self._restart_pending:
                self._restart_pending = False
                await self.restart_stt()

    async def _handle_final(self, text: str, confidence: float, provider: str = "mock",
                            stt_lang: str | None = None) -> None:
        text = (text or "").strip()
        if not text or self.phase in ("review", "submitted"):
            return
        if is_command(text, "next", self.form) or is_command(text, "repeat", self.form):
            await self._command(text, confidence, provider)
            return
        # one STT segment may hold the ASHA's question AND the family's answer: handle turn by turn
        for turn in split_turns(text):
            if self.paused or self.phase in ("review", "submitted"):
                break
            await self._turn(turn, confidence, provider, stt_lang)

    async def _store_transcript(self, text: str, confidence: float, speaker: str, provider: str,
                                field_id: str | None) -> int:
        tid = await self.writer.submit(self.repo.add_transcript, text, confidence, speaker, provider, field_id)
        self.last_transcript_id = tid
        return tid

    async def _command(self, text: str, confidence: float, provider: str) -> None:
        advance_requested = is_command(text, "next", self.form)
        if advance_requested:
            self._turn_revision += 1
        tid = await self._store_transcript(text, confidence, "asha", provider, self.pointer)
        await self.emit({"type": "final_transcript", "transcript_id": tid, "text": text, "speaker": "asha",
                         "confidence": round(confidence, 2), "field_id": self.pointer, "reason": "command"})
        if advance_requested:
            if self.pointer:  # optional fields are simply skipped; required ones come back at the end
                optional = not self.form["by_id"][self.pointer].get("required")
                self.m(self.pointer)["status"] = "skipped" if optional else "skipped_by_worker"
                await self.emit(self.progress())
            await self.advance()
        elif self.pointer:
            await self.emit(self.ask_event(self.pointer, reask=True))

    async def _turn(self, text: str, confidence: float, provider: str, stt_lang: str | None) -> None:
        cls = classify(text, self.form)
        cls = {**cls, **{k: self.for_member(cls.get(k)) for k in ("field_id", "topic") if cls.get(k)},
               "candidates": [self.for_member(c) for c in cls.get("candidates") or []]}
        speaker = cls["speaker"]
        form = self.form["by_id"]
        asked = cls.get("field_id") if speaker == "asha" else None
        if asked and (not applies(form[asked], self.answers) or form[asked]["section"] == "general"):
            asked = None
        target = None
        volunteered = False
        plan = (burst.plan_burst(text, pointer=self.pointer, answers=self.answers, meta=self.meta, form=self.form)
                if speaker == "family" else None)
        result = None
        mapped_fields: list[str] = []
        if plan is not None:
            result = await self._resolve_burst(plan, text, confidence)
            if result is None:
                return
            mapped_fields = [item.field_id for item in result.accepted]
            target = plan.pointer if result.pointer_outcome.kind != "untouched" else next(iter(mapped_fields), None)
            volunteered = target is not None and target != plan.pointer
        elif speaker == "family" and not self.pointer:
            topic = cls.get("topic")
            if (topic and applies(form[topic], self.answers) and form[topic]["section"] != "general"
                    and extraction.extract(topic, text, self.form).status == "none"):
                # Names a CBAC topic but answers nothing, with no question open: that is the ASHA asking and STT
                # lost the question form ("दारू पिता का?" heard as "दारू पिटका."). Treat it as her question.
                speaker, asked = "asha", topic
                cls = {**cls, "reason": "names a topic but answers nothing -> question"}
        if plan is None and speaker == "family":
            target = self.pointer
            vf = cls.get("field_id")
            if not target and vf and applies(form[vf], self.answers) and self.m(vf)["status"] not in DONE_STATUSES:
                target, volunteered = vf, True  # "माझं वय बावन्न आहे" with no open question -> age
        tid = await self._store_transcript(text, confidence, speaker, provider, asked or target)
        det = detect(text, self.form)
        if not det["lang"] and stt_lang:  # e.g. Sarvam auto-detect returned "hi-IN"
            det = {**det, "lang": stt_lang[:2], "languages": [stt_lang[:2]]}
        event = {"type": "final_transcript", "transcript_id": tid, "text": text, "speaker": speaker,
                 "confidence": round(confidence, 2), "field_id": asked or target, "reason": cls["reason"],
                 "asked_field": asked, "mapped_to": target, "volunteered": volunteered,
                 "lang": det["lang"], "languages": det["languages"], "mixed": det["mixed"], "lang_tag": lang_label(det)}
        if result is not None:
            if not await self._commit_burst(result, tid, confidence=confidence):
                return
            event.update(burst=True, mapped_fields=mapped_fields)
        await self.emit(event)
        if speaker == "asha":
            if asked:
                if asked != self.pointer or self.mode == "manual":
                    await self.goto(asked, source="asha")
            elif self.mode == "manual":
                cands = cls.get("candidates") or [self.for_member(f) for f, _ in topic_scores(text, self.form)[:3]]
                await self.emit({"type": "unrecognised_question", "transcript_id": tid, "text": text,
                                 "candidates": [{"field_id": c, "labels": dict(form[c]["label"])} for c in cands
                                                if c in form and applies(form[c], self.answers)][:3]})
            return
        if speaker == "filler":
            return
        await self.observe_language(det)
        if plan is not None and result is not None:
            if confidence >= CONF_REJECT:
                self.low_conf_streak = 0
            await self._publish_burst(result, tid, plan.pointer)
        elif target:
            await self.answer(target, text, confidence)
        else:
            await self.emit({"type": "unmapped", "transcript_id": tid, "text": text})

    async def relabel(self, transcript_id: int, speaker: str) -> None:
        """The ASHA corrected who said something (no diarization is perfect). Re-run that turn with the new label."""
        if speaker not in ("asha", "family"):
            return
        found = await self.writer.submit(self.repo.relabel, transcript_id, speaker)
        if found is None:
            return
        text, conf = found
        await self.emit({"type": "relabeled", "transcript_id": transcript_id, "speaker": speaker})
        if speaker == "asha":
            cls = classify(text, self.form)
            fid = self.for_member(cls.get("field_id") or next((f for f, _ in topic_scores(text, self.form)), None))
            if fid:
                await self.goto(fid, source="asha")
        elif self.pointer:
            await self.answer(self.pointer, text, conf)

    async def set_interview_mode(self, mode: str) -> None:
        if mode not in INTERVIEW_MODES or mode == self.mode:
            return
        self._turn_revision += 1
        self.mode = mode
        self.save()
        await self.emit({"type": "mode", "mode": mode})
        if self.phase in ("review", "submitted"):
            return
        if mode == "auto":  # JanVaani takes over asking, starting with the open or next question
            self.pointer = self.pointer or self.next_field()
            if self.pointer:
                await self.emit(self.ask_event(self.pointer))
            else:
                await self.finish()
        else:
            self.pointer = None
            await self.emit(self.awaiting_event())

    # ------------------------------------------------------------ answering
    async def _resolve_burst(self, plan: burst.BurstPlan, text: str, confidence: float) -> burst.BurstResult | None:
        spans = None
        if (confidence >= CONF_REJECT and plan.unresolved
                and type(self.llm).extract_burst is not LLMProvider.extract_burst):
            revision, phase = self._turn_revision, self.phase
            form = self.form["by_id"]
            candidates = [form[fid] for fid in plan.unresolved]
            try:
                spans = await asyncio.wait_for(self.llm.extract_burst(candidates, text, self.lang),
                                               timeout=settings.ai_refine_timeout_s)
            except Exception as exc:
                log.warning("Burst extraction failed: %s", type(exc).__name__)
            if (self.paused or self._turn_revision != revision or self.phase != phase or self.pointer != plan.pointer):
                return None
        # A worker can edit answers while the provider waits. Validate against the live record.
        return burst.resolve_burst(plan, answers=self.answers, meta=self.meta, confidence=confidence, spans=spans or [],
                                   form=self.form)

    async def _commit_burst(self, result: burst.BurstResult, transcript_id: int, *, confidence: float) -> bool:
        outcome = result.pointer_outcome
        if not result.accepted and outcome.kind == "untouched":
            return True
        pointer = self.pointer
        answers = dict(self.answers)
        meta = {fid: dict(item) for fid, item in self.meta.items()}
        flags = list(self.flags)
        rows = []
        for item in result.accepted:
            fid = item.field_id
            answers[fid] = item.value
            details = meta.setdefault(fid, {"attempts": 0, "clarifications": 0})
            details.update(status="ok", value=item.value, method=item.method, confidence=round(item.confidence, 2),
                           transcript=item.clause.text, volunteered=fid != pointer)
            rows.append(ExtractionRow(field_id=fid, value=item.value, confidence=item.confidence, method=item.method,
                                      status="ok", transcript_id=transcript_id))
        answers.update(result.derived_answers)
        for fid in result.cleared_fields:
            answers.pop(fid, None)
            meta.pop(fid, None)

        if pointer and outcome.clause is not None and outcome.kind != "accepted":
            details = meta.setdefault(pointer, {"status": "pending", "attempts": 0, "clarifications": 0})
            details["transcript"] = outcome.clause.text
            if outcome.invalid_value is not None:
                details["last_invalid"] = outcome.invalid_value
            if outcome.kind == "skipped":
                if self.form["by_id"][pointer].get("required"):
                    details["status"] = "needs_review"
                    if "needs_review" not in flags:
                        flags.append("needs_review")
                    rows.append(ExtractionRow(field_id=pointer, value=None, confidence=confidence, method="rule",
                                              status="dont_know", transcript_id=transcript_id))
                else:
                    answers[pointer] = None
                    details.update(status="skipped", value=None, confidence=round(confidence, 2), method="rule")

        # The review and PDF endpoints read the record in a separate database session. The new state is the
        # session's at once (nothing else may run on the old one while the write is in flight); it is put back if
        # the record turned out to be submitted meanwhile.
        before = (self.answers, self.meta, self.flags)
        snap = self._snapshot(answers, meta, flags)
        self.answers, self.meta, self.flags = answers, meta, flags
        if await self.writer.submit(self.repo.save, snap, tuple(rows)):
            return True
        if self.answers is answers:
            self.answers, self.meta, self.flags = before
        return False

    async def _publish_burst(self, result: burst.BurstResult, transcript_id: int, pointer: str | None) -> None:
        outcome = result.pointer_outcome
        skipped = outcome.kind == "skipped"
        pdf_updated = bool(result.accepted) or (skipped and pointer is not None and self.m(pointer)["status"] == "skipped")
        for item in result.accepted:
            event = self._extracted_event(item.field_id, item.value, item.confidence, item.method, item.clause.text,
                                          score=result.score)
            event.update(burst=True, transcript_id=transcript_id, volunteered=item.field_id != pointer)
            if item.field_id == "age" and result.derived_answers:
                event["derived_answers"] = result.derived_answers
            if item.field_id == "sex" and result.cleared_fields:
                event["cleared_fields"] = list(result.cleared_fields)
            await self.emit(event)

        if result.accepted or skipped:
            await self.emit(self.progress())
        if pdf_updated:
            await self.emit({"type": "pdf_updated"})

        if self.paused or self.phase in ("review", "submitted") or self.pointer != pointer:
            return
        if pointer and outcome.kind == "low_confidence":
            await self._reask_low_confidence(pointer)
        elif pointer and outcome.kind == "reask" and outcome.issue is not None:
            await self.reask(pointer, outcome.issue.code, outcome.issue)
        elif pointer and outcome.kind == "clarify":
            await self.clarify(pointer, list(outcome.candidates), pdf_already_updated=pdf_updated)
        elif result.accepted or skipped:
            await self.advance(pdf_already_updated=pdf_updated)

    async def _reask_low_confidence(self, fid: str) -> None:
        self.low_conf_streak += 1
        if self.low_conf_streak >= 2:
            self.flag("noisy")
            await self.emit({"type": "noise", "text": phrase(self.lang, "noisy")})
        await self.reask(fid, "low_confidence", ValidationIssue(field_id=fid, code="invalid",
                                                                 message="Low recognition confidence"))

    async def answer(self, fid: str, text: str, confidence: float) -> None:
        f = self.form["by_id"][fid]
        meta = self.m(fid)
        meta["transcript"] = text
        if confidence < CONF_REJECT:
            await self._reask_low_confidence(fid)
            return
        self.low_conf_streak = 0

        ex = extraction.extract(fid, text, self.form)
        if ex.status in ("none", "ambiguous"):
            try:
                llm = await asyncio.wait_for(self.llm.extract(f, text, self.lang), timeout=settings.ai_refine_timeout_s)
            except Exception as e:  # noqa: BLE001  timeout / provider down: the rules decide alone
                log.warning("LLM fallback failed for %s: %s", fid, type(e).__name__)
                llm = None
            if llm is not None:
                ex = extraction.Extraction("ok", llm["value"], float(llm["confidence"]), method="llm",
                                           meta={"evidence": llm.get("evidence", "")})
        if ex.status == "skipped" and ex.meta.get("dont_know") and f.get("required"):
            # "माहीत नाही" / "पता नहीं" / "don't know": never stored as the answer; a required field goes to review
            self._record_extraction(fid, None, confidence, "rule", "dont_know")
            await self.skip(fid)
            return
        if ex.status == "skipped" and not f.get("required"):
            meta.update(status="skipped", value=None, confidence=round(confidence, 2), method="rule")
            self.answers[fid] = None
            await self._accepted(fid, None, confidence, "rule", text)
            return
        if ex.status == "ambiguous":
            await self.clarify(fid, ex.candidates)
            return
        if ex.status != "ok":
            await self.reask(fid, "invalid", ValidationIssue(field_id=fid, code="invalid",
                                                             message=f"No answer for '{f['label']['en']}' found in what was said"))
            return
        value, issues = validate_field(fid, ex.value, self.answers, form=self.form)
        if issues:
            meta["last_invalid"] = ex.value
            await self.reask(fid, issues[0].code, issues[0])
            return
        messy = ex.method == "rule" and extraction.needs_ai(fid, ex, self.form)
        if messy:  # still looks like a sentence: shown now but "needs a look" until the AI has cleaned it
            ex.confidence = min(ex.confidence, extraction.CONF_WEAK)
        conf = min(confidence, ex.confidence)
        self._record_extraction(fid, value, conf, ex.method, "ok")
        self.answers[fid] = value
        meta.update(status="ok", confidence=round(conf, 2), method=ex.method, value=value, extra=ex.meta)
        if messy and type(self.llm).extract_span is not LLMProvider.extract_span:
            meta["ai"] = "pending"
            task = asyncio.create_task(self._refine(fid, text, value, confidence, self.last_transcript_id))
            self._bg.add(task)
            task.add_done_callback(self._bg.discard)
        await self._accepted(fid, value, conf, ex.method, text)

    async def _refine(self, fid: str, text: str, rule_value: Any, stt_conf: float, tid: int | None) -> None:
        """Background clean-up of a free-text answer that still holds a sentence ("I live in Shivapur near the
        temple"). The interview has already moved on; when the AI answers (usually within a second), the stored value
        is replaced by the words it copied from the transcript, after the server checked they are really there.
        Timeout, failure, a refused or invalid span: the rule value stays, marked for the ASHA to check."""
        f = self.form["by_id"][fid]
        try:
            res = await asyncio.wait_for(self.llm.extract_span(f, text, self.lang), timeout=settings.ai_refine_timeout_s)
        except Exception as e:  # noqa: BLE001
            log.warning("AI clean-up failed for %s: %s", fid, type(e).__name__)
            res = None
        meta = self.m(fid)
        if meta.get("status") != "ok" or meta.get("method") != "rule" or meta.get("value") != rule_value:
            return  # answered again or corrected meanwhile: leave it
        if res is None:
            meta["ai"] = "unavailable"
            self.save()
            return
        if res["status"] == "no_answer":
            meta["ai"] = "not_an_answer"  # stays amber: the ASHA decides in the review
            self.save()
            return
        if res["status"] == "dont_know":
            value = None
            meta.update(status="needs_review" if f.get("required") else "skipped", value=None, method="ai", ai="dont_know")
            if f.get("required"):
                self.flag("needs_review")
            conf = CONF_AI
        else:
            span = extraction.verify_span(res["value"], text)
            value, issues = validate_field(fid, extraction.tidy(fid, span, self.form), self.answers, form=self.form) if span else (None, ["not in transcript"])
            if issues:
                meta["ai"] = "rejected"
                self.save()
                return
            conf = min(stt_conf, CONF_AI)
            meta.update(value=value, confidence=round(conf, 2), method="ai", ai="cleaned", rule_value=rule_value)
        self.answers[fid] = value
        self._record_extraction(fid, value, conf, "ai", "ok" if value is not None else "dont_know", tid)
        self.save()
        await self.emit({"type": "answer_refined", **self._answer_event_fields(f, value, conf, "ai"),
                         "previous": rule_value})
        await self.emit(self.progress())
        await self.emit({"type": "pdf_updated"})

    def _record_extraction(self, fid: str, value: Any, conf: float, method: str, status: str,
                           tid: int | None = None) -> None:
        self.writer.submit(self.repo.add_extraction,
                           ExtractionRow(field_id=fid, value=copy.deepcopy(value), confidence=conf, method=method,
                                         status=status, transcript_id=tid or self.last_transcript_id))

    def _answer_event_fields(self, f: dict[str, Any], value: Any, conf: float, method: str) -> dict[str, Any]:
        return {"field_id": f["id"], "value": value, "labels": dict(f["label"]),
                "display": display_value(f, value, self.lang),
                "displays": {lang: display_value(f, value, lang) for lang in LANGS}, "confidence": round(conf, 2),
                "badge": "green" if conf >= CONF_GREEN else "amber", "method": method}

    def _extracted_event(self, fid: str, value: Any, conf: float, method: str, text: str, *,
                         score: dict[str, Any] | None = None) -> dict[str, Any]:
        f = self.form["by_id"][fid]
        warns = [{**w.model_dump(), "message": phrase(self.lang, w.phrase) if w.phrase else w.message}
                 for w in warnings_for(self.answers, form=self.form) if w.field_id == fid]
        return {"type": "answer_extracted", **self._answer_event_fields(f, value, conf, method),
                "volunteered": bool(self.meta.get(fid, {}).get("volunteered")),
                "transcript": text, "warnings": warns, "score": scoring.compute(self.answers, self.form) if score is None else score}

    async def _accepted(self, fid: str, value: Any, conf: float, method: str, text: str) -> None:
        apply_field_effects(fid, self.answers, self.meta, form=self.form)  # derived scores + drop answers whose condition no longer holds
        await self.emit(self._extracted_event(fid, value, conf, method, text))
        await self.emit(self.progress())
        await self.emit({"type": "pdf_updated"})
        await self.advance()

    async def reask(self, fid: str, code: str, issue: ValidationIssue) -> None:
        meta = self.m(fid)
        await self.emit({"type": "validation_failed", "field_id": fid, "issues": [issue.model_dump()]})
        if meta["attempts"] >= MAX_REASKS:
            await self.to_manual(fid)
            return
        meta["attempts"] += 1
        self.phase = "reask"
        self.save()
        prompts = self.form["by_id"][fid]["prompts"]
        question = prompts[self.lang]
        key = {"missing": "reask_missing", "out_of_range": "reask_out_of_range", "contradiction": "reask_contradiction",
               "low_confidence": "reask_low_confidence"}.get(code, "reask_invalid")
        await self.emit({"type": "reask", "field_id": fid, "kind": "low_confidence" if code == "low_confidence" else "reask",
                         "silent": self.mode == "manual",  # manual mode: hint for the ASHA, JanVaani does not speak
                         "code": code, "message": issue.message, "question": question,
                         "text": phrase(self.lang, key, question=question, detail=issue.detail), "lang": self.lang,
                         "texts": {lang: phrase(lang, key, question=prompts[lang], detail=issue.detail) for lang in LANGS},
                         "attempt": meta["attempts"], "max_attempts": MAX_REASKS,
                         "options": self.question_event(fid)["options"]})

    async def clarify(self, fid: str, candidates: list[Any], *, pdf_already_updated: bool = False) -> None:
        meta = self.m(fid)
        f = self.form["by_id"][fid]
        if meta["clarifications"] >= MAX_CLARIFY:
            meta["status"] = "needs_review"
            self.flag("needs_review")
            await self.emit({"type": "validation_failed", "field_id": fid, "issues": [ValidationIssue(
                field_id=fid, code="contradiction", message="Answer still ambiguous after 2 clarifications: left for review").model_dump()]})
            await self.advance(pdf_already_updated=pdf_already_updated)
            return
        meta["clarifications"] += 1
        self.phase = "clarify"
        self.save()
        labels = [display_value(f, c, self.lang) for c in candidates]
        texts = {lang: phrase(lang, "clarify_ambiguous", options=" / ".join(display_value(f, c, lang) for c in candidates))
                 for lang in LANGS}
        await self.emit({"type": "reask", "field_id": fid, "kind": "clarify", "code": "contradiction",
                         "silent": self.mode == "manual",
                         "message": "More than one answer heard", "question": f["prompts"][self.lang],
                         "text": texts[self.lang], "texts": texts, "lang": self.lang,
                         "attempt": meta["clarifications"], "max_attempts": MAX_CLARIFY,
                         "options": [{"value": c, "label": lbl} for c, lbl in zip(candidates, labels)]})

    async def to_manual(self, fid: str) -> None:
        meta = self.m(fid)
        meta["status"] = "manual_pending"
        self.flag("manual_entry")
        self.phase = "manual"
        self.save()
        await self.emit({"type": "manual_entry", "field_id": fid, "text": phrase(self.lang, "manual_entry"), "lang": self.lang,
                         "silent": self.mode == "manual",
                         "texts": {lang: phrase(lang, "manual_entry") for lang in LANGS},
                         "question": self.question_event(fid)})

    async def manual(self, fid: str, value: Any) -> None:
        """Typed answer from the ASHA worker (manual entry, 'Type instead', clarification pick)."""
        f = self.form["by_id"].get(fid)
        if not f:
            return
        if f["type"] in ("int", "number") and isinstance(value, str):
            ex = extraction.extract(fid, value, self.form)
            value = ex.value if ex.status == "ok" else value
        coerced, issues = validate_field(fid, value, self.answers, form=self.form)
        if issues:
            await self.emit({"type": "validation_failed", "field_id": fid, "issues": [i.model_dump() for i in issues],
                             "manual": True})
            return
        was_manual = self.m(fid)["status"] == "manual_pending"
        self._turn_revision += 1
        self._record_extraction(fid, coerced, 1.0, "manual", "ok")
        self.answers[fid] = coerced
        self.m(fid).update(status="manual" if was_manual else "ok", confidence=1.0, method="manual", value=coerced)
        self.pointer = fid
        await self._accepted(fid, coerced, 1.0, "manual", str(value))

    async def skip(self, fid: str) -> None:
        self._turn_revision += 1
        meta = self.m(fid)
        meta["status"] = "skipped" if not self.form["by_id"][fid].get("required") else "needs_review"
        if meta["status"] == "needs_review":
            self.flag("needs_review")
        self.pointer = fid
        await self.emit(self.progress())
        await self.advance()

    # ------------------------------------------------------------ end of interview
    def public_answers(self) -> dict[str, Any]:
        return dict(self.answers)

    async def finish(self, force: bool = False, *, pdf_already_updated: bool = False) -> None:
        """End of interview. Normally missing answers are re-asked first (up to MAX_REASKS each). With `force` (the
        ASHA chose "Review now" after Stop) nothing is re-asked: every unanswered question is marked for review in
        one step and the review opens. Validation is unchanged, so submit still needs the required answers."""
        self._turn_revision += 1
        if force and self.phase not in ("review", "submitted"):
            for f in applicable_fields(self.answers, self.form):
                fid = f["id"]
                if f["type"] in COMPUTED or self.m(fid)["status"] in DONE_STATUSES | {"needs_review", "manual_pending"}:
                    continue
                if f.get("required"):
                    self.m(fid)["status"] = "needs_review"
                    self.flag("needs_review")
                else:
                    self.m(fid)["status"] = "skipped"
                self.m(fid)["stopped"] = True  # parked by Stop: resume() asks it again
            await self.emit(self.progress())
        issues = validate_record(self.answers, form=self.form)
        # Re-ask fields that can still be re-asked; others go to review with their issue shown.
        for issue in issues:
            meta = self.m(issue.field_id)
            if meta["status"] not in ("needs_review", "manual_pending") and meta["attempts"] < MAX_REASKS \
                    and spoken(self.form["by_id"][issue.field_id]) and self.phase != "review" and not force:
                self.pointer = issue.field_id
                await self.reask(issue.field_id, issue.code, issue)
                return
        if any(i.code == "contradiction" for i in issues):
            self.flag("contradiction")
        self.phase = "review"
        self.pointer = None
        self.save()
        await self.emit({"type": "done", "text": phrase(self.lang, "all_done"),
                         "texts": {lang: phrase(lang, "all_done") for lang in LANGS}, "issues": [i.model_dump() for i in issues],
                         "answers": self.public_answers(), "field_meta": self.meta,
                         "score": scoring.compute(self.answers, self.form), "warnings": [w.model_dump() for w in warnings_for(self.answers, form=self.form)],
                         "flags": self.flags, **({"pdf_already_updated": True} if pdf_already_updated else {})})

    async def reopen(self) -> bool:
        """Undo "Review now" so the interview continues where it stopped. Reloads the record first: answers corrected
        in the review screen are kept (and not overwritten by this session's older copy). Only the questions Stop
        parked go back to unanswered; real review cases stay. False when there is nothing to resume (not in review,
        or already submitted)."""
        await self.writer.flush()
        try:
            rec = await asyncio.to_thread(self._load)
        except LookupError:
            return False
        if rec.locked or self.phase != "review":
            return False
        self.paused = False
        for meta in self.meta.values():
            if meta.pop("stopped", False) and meta.get("status") in ("needs_review", "skipped"):
                meta["status"] = "pending"
        if "needs_review" in self.flags and not any(m.get("status") == "needs_review" for m in self.meta.values()):
            self.flags.remove("needs_review")
        self.phase = "asking"
        self.pointer = None
        self.save()
        return True

    async def resume(self) -> bool:
        """Resume after Stop / review: reopen, tell the browser, then continue with the next open question."""
        if not await self.reopen():
            await self.emit({"type": "error", "message": "This interview cannot be resumed"})
            return False
        await log_event(self.user.id, self.record_id, "interview_resumed")
        await self.emit({"type": "resumed"})
        return True

    async def set_conv_mode(self, mode: str) -> None:
        """Conversation language chosen by the ASHA: 'auto' (follow the respondent) or a fixed mr/hi/en."""
        if mode not in CONV_MODES:
            return
        if mode != self.conv_mode:
            self._turn_revision += 1
        previous = self.lang
        self.conv_mode = mode
        if mode in LANGS:
            self.lang = mode
        self._pending_lang = (None, 0)
        self.save()
        await self.emit(self.language_event(self.lang != previous, previous))
        await self.restart_stt()
        if self.pointer and self.phase not in ("review", "submitted"):
            self._switch_note = self.lang != previous
            await self.emit(self.ask_event(self.pointer, reask=self.lang != previous))


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


async def log_event(user_id: int, record_id: str, action: str, **detail: Any) -> None:
    await asyncio.to_thread(RecordRepository(record_id).audit, user_id, action, **detail)
