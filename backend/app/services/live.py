"""Interviews open on a device right now (process memory: one server instance, see SRS L-01)."""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..session import InterviewSession


SESSIONS: dict[str, InterviewSession] = {}  # interviews with an open connection: edits made meanwhile reach them


LIVE: dict[str, int] = {}  # record id -> open connections now (an ASHA's device; a reconnect briefly makes two)
