"""Persistence for a live interview, kept off the event loop.

`RecordRepository` holds the database work an interview needs (plain, synchronous SQLAlchemy). `OrderedWriter` runs
those calls for one interview in a worker thread, strictly in the order they were made, so one interview's writes
never wait on, or block, any other interview. Callers snapshot the data when they submit a write: a write that runs
a moment later stores what the interview looked like when it was asked for.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, TypeVar

from .db import ExtractedAnswer, Record, Transcript, audit, get_db

log = logging.getLogger("JanVaani.repository")
T = TypeVar("T")


@dataclass(frozen=True)
class RecordSnapshot:
    """What an interview writes to its record. Copied at submit time."""
    answers: dict[str, Any]
    field_meta: dict[str, dict[str, Any]]
    flags: list[str]
    state: dict[str, Any]
    language: str
    phase: str


@dataclass(frozen=True)
class LoadedRecord:
    answers: dict[str, Any]
    field_meta: dict[str, dict[str, Any]]
    flags: list[str]
    state: dict[str, Any]
    language: str | None
    locked: bool
    form_dir: Path  # the form version the record is pinned to


@dataclass(frozen=True)
class ExtractionRow:
    field_id: str
    value: Any
    confidence: float
    method: str
    status: str
    transcript_id: int | None = None


class RecordRepository:
    def __init__(self, record_id: str) -> None:
        self.record_id = record_id

    def load(self) -> LoadedRecord | None:
        from .forms import registry

        with get_db() as db:
            rec = db.get(Record, self.record_id)
            if rec is None:
                return None
            return LoadedRecord(answers=dict(rec.answers or {}),
                                field_meta={k: dict(v) for k, v in (rec.field_meta or {}).items()},
                                flags=list(rec.flags or []), state=dict(rec.state or {}), language=rec.language,
                                locked=bool(rec.locked), form_dir=registry.record_dir(db, rec))

    @staticmethod
    def _apply(rec: Record, snap: RecordSnapshot) -> None:
        rec.answers = snap.answers
        rec.field_meta = snap.field_meta
        rec.flags = snap.flags
        rec.state = snap.state
        rec.language = snap.language
        if snap.phase == "review":
            rec.status = "review"
        elif rec.status == "review":  # resumed after Stop / review: in progress again
            rec.status = "in_progress"

    def save(self, snap: RecordSnapshot, rows: tuple[ExtractionRow, ...] = ()) -> bool:
        """Write the interview's state (and extraction rows) unless the record was submitted meanwhile."""
        with get_db() as db:
            rec = db.get(Record, self.record_id)
            if rec is None or rec.locked:
                return False
            self._apply(rec, snap)
            db.add_all(self._rows(rows))
            db.commit()
            return True

    def _rows(self, rows: tuple[ExtractionRow, ...]) -> list[ExtractedAnswer]:
        return [ExtractedAnswer(record_id=self.record_id, field_id=r.field_id, value=r.value, confidence=r.confidence,
                                method=r.method, status=r.status, transcript_id=r.transcript_id) for r in rows]

    def add_extraction(self, row: ExtractionRow) -> None:
        with get_db() as db:
            db.add_all(self._rows((row,)))
            db.commit()

    def add_transcript(self, text: str, confidence: float, speaker: str, provider: str, field_id: str | None) -> int:
        with get_db() as db:
            t = Transcript(record_id=self.record_id, field_id=field_id, text=text, confidence=confidence,
                           speaker=speaker, provider=provider)
            db.add(t)
            db.commit()
            return t.id

    def relabel(self, transcript_id: int, speaker: str) -> tuple[str, float] | None:
        """Set who said a transcript of this record; its text and confidence, or None if it is not this record's."""
        with get_db() as db:
            t = db.get(Transcript, transcript_id)
            if not t or t.record_id != self.record_id:
                return None
            t.speaker = speaker
            out = (t.text, t.confidence)
            db.commit()
            return out

    def audit(self, user_id: int, action: str, **detail: Any) -> None:
        with get_db() as db:
            audit(db, action, user_id, self.record_id, **detail)


class OrderedWriter:
    """Runs blocking calls in a worker thread one after another, in submit order. `submit` never blocks the event
    loop; `flush` waits until everything submitted so far has run. Outside a running event loop (scripts, some
    tests) calls run at once."""

    def __init__(self) -> None:
        self._tail: asyncio.Future[Any] | None = None

    def submit(self, fn: Callable[..., T], *args: Any, **kwargs: Any) -> asyncio.Future[T] | concurrent.futures.Future[T]:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:  # no event loop: nothing to keep free, run now
            done: concurrent.futures.Future[T] = concurrent.futures.Future()
            done.set_result(fn(*args, **kwargs))
            return done
        prev = self._tail

        async def run() -> T:
            if prev is not None:
                await asyncio.wait({prev})  # order only: an earlier failure is logged by its own callback
            return await asyncio.to_thread(fn, *args, **kwargs)  # to_thread keeps the caller's context

        task = loop.create_task(run())
        task.add_done_callback(_log_failure)
        self._tail = task
        return task

    async def flush(self) -> None:
        tail = self._tail
        if tail is not None and not tail.done():
            await asyncio.wait({tail})


def _log_failure(task: asyncio.Future[Any]) -> None:
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:  # type and message only: never the answers being written
        log.error("record write failed: %s", type(exc).__name__)
