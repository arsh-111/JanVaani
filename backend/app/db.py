"""SQLAlchemy models (SQLite). Raw transcripts, machine extractions, human-confirmed answers, corrections and the
audit log are kept in separate tables so it is always clear what the machine heard vs what the ASHA confirmed."""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import (JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, create_engine, event, select)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from .config import settings


def now() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    password_hash: Mapped[str] = mapped_column(String(256))
    role: Mapped[str] = mapped_column(String(16))  # asha | supervisor
    full_name: Mapped[str] = mapped_column(String(120))
    profile: Mapped[dict] = mapped_column(JSON, default=dict)  # village, phc, sub_centre, mpw_anm_name


class Record(Base):
    __tablename__ = "records"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(16), default="in_progress")  # in_progress | review | submitted
    language: Mapped[str] = mapped_column(String(8), default="mr")
    answers: Mapped[dict] = mapped_column(JSON, default=dict)  # current working values (machine or edited)
    field_meta: Mapped[dict] = mapped_column(JSON, default=dict)  # per field: status, confidence, transcript, attempts
    flags: Mapped[list] = mapped_column(JSON, default=list)  # noisy | manual_entry | contradiction | needs_review
    state: Mapped[dict] = mapped_column(JSON, default=dict)  # session pointer etc. (resume after reconnect)
    locked: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # The questionnaire this record was started on, pinned for its whole life (a later version never changes it).
    # NULL on records made before the form library: they belong to the built-in CBAC form.
    form_id: Mapped[str | None] = mapped_column(String(48), nullable=True)
    form_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # The family's consent, recorded by the worker before the interview (DPDP Rules 2025): {screening, share,
    # notice_version, language, recorded_at, recorded_by, method}. NULL = never recorded: the record is never exported.
    consent: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # What the lists show, kept current on every write (summary.py): no list re-validates every record per view.
    summary_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    summary_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    to_review: Mapped[int | None] = mapped_column(Integer, nullable=True)  # NULL: not computed yet (older rows)


class FormDef(Base):
    """A questionnaire in the form library (one per paper form, e.g. CBAC, Census household schedule)."""
    __tablename__ = "forms"
    id: Mapped[str] = mapped_column(String(48), primary_key=True)  # slug, e.g. "cbac", "census_household_schedule"
    title: Mapped[dict] = mapped_column(JSON, default=dict)  # {"en", "mr", "hi"}
    status: Mapped[str] = mapped_column(String(16), default="active")  # active | archived (hidden from workers)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class FormVersion(Base):
    """One version of a form: its files live in FORM_STORE/forms/<form_id>/v<version>/ (or the built-in CBAC folder).
    draft -> published (immutable) -> retired (a newer version was published; records pinned to it still work)."""
    __tablename__ = "form_versions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    form_id: Mapped[str] = mapped_column(ForeignKey("forms.id"))
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), default="draft")  # draft | published | retired
    sha256: Mapped[str] = mapped_column(String(64), default="")
    filename: Mapped[str] = mapped_column(String(160), default="")
    builtin: Mapped[bool] = mapped_column(Boolean, default=False)  # files shipped with the app (CBAC)
    question_count: Mapped[int] = mapped_column(Integer, default=0)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    published_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class TranslationMemory(Base):
    """Approved (or machine-drafted) translations of form wording, reused by every later form: an English text
    seen once is never translated again. origin: lexicon | human | machine (machine = local IndicTrans2 draft)."""
    __tablename__ = "translation_memory"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String(400))  # normalised English text
    lang: Mapped[str] = mapped_column(String(8))
    text: Mapped[str] = mapped_column(Text)
    origin: Mapped[str] = mapped_column(String(16), default="human")
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class Transcript(Base):
    __tablename__ = "transcripts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    record_id: Mapped[str] = mapped_column(ForeignKey("records.id"), index=True)
    field_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    text: Mapped[str] = mapped_column(Text)
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    speaker: Mapped[str] = mapped_column(String(16), default="family")
    provider: Mapped[str] = mapped_column(String(16), default="mock")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ExtractedAnswer(Base):
    __tablename__ = "extracted_answers"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    record_id: Mapped[str] = mapped_column(ForeignKey("records.id"), index=True)
    field_id: Mapped[str] = mapped_column(String(64))
    value: Mapped[Any] = mapped_column(JSON, nullable=True)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    method: Mapped[str] = mapped_column(String(16), default="rule")  # rule | llm | manual
    status: Mapped[str] = mapped_column(String(16), default="ok")
    transcript_id: Mapped[int | None] = mapped_column(ForeignKey("transcripts.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ConfirmedAnswer(Base):
    __tablename__ = "confirmed_answers"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    record_id: Mapped[str] = mapped_column(ForeignKey("records.id"), index=True)
    field_id: Mapped[str] = mapped_column(String(64))
    value: Mapped[Any] = mapped_column(JSON, nullable=True)
    confirmed_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    confirmed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Correction(Base):
    __tablename__ = "corrections"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    record_id: Mapped[str] = mapped_column(ForeignKey("records.id"), index=True)
    field_id: Mapped[str] = mapped_column(String(64))
    old_value: Mapped[Any] = mapped_column(JSON, nullable=True)
    new_value: Mapped[Any] = mapped_column(JSON, nullable=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AshaEmail(Base):
    """An email address a supervisor registered for an ASHA. Only these addresses can sign up; `user_id` is set
    once the ASHA has created her account (login ID + password). One-time codes are sent to this address."""
    __tablename__ = "asha_emails"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)  # stored lower-case
    full_name: Mapped[str] = mapped_column(String(120))
    profile: Mapped[dict] = mapped_column(JSON, default=dict)  # village, phc, sub_centre, mpw_anm_name
    invited_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class EmailOtp(Base):
    """One-time code sent by email. Only an HMAC of the code is stored; single use, short-lived, few attempts."""
    __tablename__ = "email_otps"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(254), index=True)
    purpose: Mapped[str] = mapped_column(String(16))  # signup | reset
    code_hash: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # account/password set
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    action: Mapped[str] = mapped_column(String(32))  # login | session_start | save | edit | submit | login_failed
    record_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


_engine = None
SessionLocal: sessionmaker | None = None


def init_db(url: str | None = None) -> None:
    global _engine, SessionLocal
    url = url or settings.database_url
    if url.startswith("sqlite:///") and ":memory:" not in url:
        Path(url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
    sqlite = url.startswith("sqlite")
    # timeout: a writer waits for another writer's lock instead of failing at once with "database is locked"
    _engine = create_engine(url, connect_args={"check_same_thread": False, "timeout": 15} if sqlite else {})
    if sqlite and ":memory:" not in url:
        event.listen(_engine, "connect", _sqlite_pragmas)
    SessionLocal = sessionmaker(bind=_engine, expire_on_commit=False)
    Base.metadata.create_all(_engine)
    _add_missing_columns(_engine)
    with SessionLocal() as db:
        seed(db)
    from .forms import registry  # the form library: built-in CBAC + every uploaded form version
    from . import summary

    summary.install()
    with SessionLocal() as db:
        registry.sync(db)
    with SessionLocal() as db:
        summary.backfill(db)


def _sqlite_pragmas(conn: Any, _record: Any) -> None:
    """WAL: readers never wait for a writer, and a commit is one append (live interviews write on every answer).
    synchronous=NORMAL is safe with WAL: a power cut can lose the last commit, never corrupt the file."""
    cur = conn.cursor()
    try:
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.execute("PRAGMA busy_timeout=15000")
    finally:
        cur.close()


# Indexes for the queries behind every list screen; created on existing databases too (IF NOT EXISTS).
_INDEXES = (
    "CREATE UNIQUE INDEX IF NOT EXISTS ix_tm_source_lang ON translation_memory (source, lang)",  # translation lookups
    "CREATE INDEX IF NOT EXISTS ix_records_owner_created ON records (created_by, created_at)",  # a worker's records
    "CREATE INDEX IF NOT EXISTS ix_records_created ON records (created_at)",  # the supervisor's list
    "CREATE INDEX IF NOT EXISTS ix_records_status_updated ON records (status, updated_at)",  # abandoned drafts
    "CREATE INDEX IF NOT EXISTS ix_records_status_submitted ON records (status, submitted_at)",  # exports
    "CREATE INDEX IF NOT EXISTS ix_audit_action_id ON audit_log (action, id)",  # sign-in activity, export log
    "CREATE INDEX IF NOT EXISTS ix_form_versions_form ON form_versions (form_id, version)",
)


# create_all() never alters an existing table: columns added later are added here (SQLite ALTER TABLE ADD COLUMN).
_NEW_COLUMNS = {"records": {"form_id": "VARCHAR(48)", "form_version": "INTEGER", "consent": "JSON",
                            "summary_name": "VARCHAR(120)", "summary_score": "INTEGER", "to_review": "INTEGER"}}


def _add_missing_columns(engine) -> None:
    from sqlalchemy import inspect, text

    insp = inspect(engine)
    with engine.begin() as conn:
        for table, cols in _NEW_COLUMNS.items():
            have = {c["name"] for c in insp.get_columns(table)}
            for name, sqltype in cols.items():
                if name not in have:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {sqltype}"))
    with engine.begin() as conn:
        for ddl in _INDEXES:
            conn.execute(text(ddl))


def get_db() -> Session:
    assert SessionLocal is not None, "init_db() not called"
    return SessionLocal()


# ------------------------------------------------------------------ passwords
PBKDF2_ITERATIONS = int(os.environ.get("PBKDF2_ITERATIONS", "600000"))  # OWASP guidance for PBKDF2-HMAC-SHA256


def hash_password(pw: str, salt: str | None = None, iterations: int = PBKDF2_ITERATIONS) -> str:
    """'pbkdf2$<iterations>$<salt>$<hex>'. Older hashes ('<salt>$<hex>', 100k iterations) still verify."""
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), iterations).hex()
    return f"pbkdf2${iterations}${salt}${digest}"


def verify_password(pw: str, stored: str) -> bool:
    try:
        if stored.startswith("pbkdf2$"):
            _, it, salt, _ = stored.split("$", 3)
            return secrets.compare_digest(hash_password(pw, salt, int(it)), stored)
        salt, digest = stored.split("$", 1)  # legacy format
        return secrets.compare_digest(hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 100_000).hex(), digest)
    except (ValueError, TypeError):
        return False


SEED_USERS = [
    # Synthetic demo users only.
    {"username": "asha", "password": os.environ.get("DEMO_ASHA_PASSWORD", "asha123"), "role": "asha",
     "full_name": "Sunita Demo (User)",
     "profile": {"name": "Sunita Demo", "village": "Shivapur (demo)", "phc": "Wadgaon PHC (demo)",
                 "sub_centre": "Shivapur SC (demo)", "mpw_anm_name": "Rekha Demo (ANM)"}},
    {"username": "supervisor", "password": os.environ.get("DEMO_SUPERVISOR_PASSWORD", "super123"), "role": "supervisor",
     "full_name": "Anil Demo (Supervisor)", "profile": {"name": "Anil Demo"}},
]


def seed(db: Session) -> None:
    for u in SEED_USERS:
        existing = db.scalar(select(User).where(User.username == u["username"]))
        if existing is None:
            db.add(User(username=u["username"], password_hash=hash_password(u["password"]), role=u["role"],
                        full_name=u["full_name"], profile=u["profile"]))
        elif existing.full_name == "Sunita Demo (ASHA)":  # databases seeded before the neutral wording
            existing.full_name = u["full_name"]
    db.commit()


def audit(db: Session, action: str, user_id: int | None = None, record_id: str | None = None, **detail: Any) -> None:
    db.add(AuditLog(user_id=user_id, action=action, record_id=record_id, detail=json.loads(json.dumps(detail, default=str))))
    db.commit()
