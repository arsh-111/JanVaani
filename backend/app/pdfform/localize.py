"""Marathi / Hindi wording for an uploaded form, without any external service.

In this order, for every text of a draft (title, section titles, question labels, spoken prompts, option labels):
  1. translation memory (DB table translation_memory): wording translated before, by a supervisor ("human"), from
     the CBAC lexicon ("lexicon") or an earlier local machine draft ("machine"). Seen once, never translated again.
  2. the local IndicTrans2 model (app/mt.py), only when the supervisor asks for it (POST .../translate) and the
     model is installed. Its wording is marked as a machine draft in the review screen.
  3. otherwise the text stays English and the review screen counts it as untranslated, for the supervisor to type.
Whatever the supervisor types in the review screen goes into the memory, so the next form starts better.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Iterator

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..forms import LANGS, reload_form

TARGETS = [lang for lang in LANGS if lang != "en"]


def key(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip().casefold()[:400]


def _tm():
    from ..db import TranslationMemory

    return TranslationMemory


def _row(db: Session, text: str, lang: str):
    TM = _tm()
    return db.scalars(select(TM).where(TM.source == key(text), TM.lang == lang)).first()


def lookup(db: Session, text: str, lang: str) -> str | None:
    row = _row(db, text, lang)
    return row.text if row else None


def remember(db: Session, text_en: str, lang: str, text: str, origin: str, user_id: int | None = None) -> None:
    """Store a translation. Human wording always wins; a machine or lexicon text never overwrites a human one."""
    text = (text or "").strip()
    if not text_en or not text or lang not in TARGETS or text == text_en:
        return
    TM = _tm()
    row = db.scalars(select(TM).where(TM.source == key(text_en), TM.lang == lang)).first()
    if row is None:
        db.add(TM(source=key(text_en), lang=lang, text=text, origin=origin, approved_by=user_id))
    elif origin == "human" or row.origin != "human":
        row.text, row.origin, row.approved_by = text, origin, user_id
    db.commit()


def seed_from_lexicon(db: Session) -> None:
    """The CBAC lexicon's Marathi / Hindi wording (labels, prompts, options, sections) seeds an empty memory."""
    if db.scalars(select(_tm())).first() is not None:
        return
    from .build import load_lexicon

    lex = load_lexicon()
    rows: dict[tuple[str, str], str] = {}
    texts = [s.get("title", {}) for s in lex.get("sections", [])]
    for f in lex.get("fields", []):
        texts += [f.get("label", {}), f.get("prompts", {})] + [o.get("label", {}) for o in f.get("options", [])]
    for opts in lex.get("option_sets", {}).values():
        texts += [o.get("label", {}) for o in opts]
    for t in texts:
        for lang in TARGETS:
            if t.get("en") and t.get(lang) and t[lang] != t["en"]:
                rows.setdefault((key(t["en"]), lang), t[lang])
    TM = _tm()
    db.add_all(TM(source=src, lang=lang, text=text, origin="lexicon") for (src, lang), text in rows.items())
    db.commit()


def _texts(form: dict[str, Any]) -> Iterator[dict[str, str]]:
    """Every translatable {lang: text} of a stored questionnaire (excluded questions are skipped)."""
    for k in ("title", "short_title"):
        if isinstance(form.get(k), dict):
            yield form[k]
    for s in form.get("sections", []):
        yield s.setdefault("title", {})
    for f in form.get("fields", []):
        if f.get("excluded"):
            continue
        yield f.setdefault("label", {})
        yield f.setdefault("prompts", {})
        for o in f.get("options", []):
            yield o.setdefault("label", {})


def _missing(t: dict[str, str], lang: str) -> bool:
    return bool(t.get("en")) and (not t.get(lang) or t.get(lang) == t["en"])


def _load(d: Path) -> dict[str, Any]:
    return json.loads((d / "form.json").read_text(encoding="utf-8"))


def _save(d: Path, form: dict[str, Any]) -> None:
    (d / "form.json").write_text(json.dumps(form, ensure_ascii=False, indent=1), encoding="utf-8")
    reload_form()


def fill_from_memory(db: Session, d: Path, form: dict[str, Any] | None = None, fresh: bool = False) -> int:
    """Put remembered wording into every untranslated text of the draft in folder d. On a fresh upload (`fresh`)
    a supervisor's own wording also replaces what the build borrowed from the lexicon for the same English text.
    Returns how many texts were filled."""
    seed_from_lexicon(db)
    own = form is None
    form = form if form is not None else _load(d)
    n = 0
    for t in _texts(form):
        for lang in TARGETS:
            if not t.get("en"):
                continue
            row = _row(db, t["en"], lang)
            if row and (_missing(t, lang) or (fresh and row.origin == "human" and t.get(lang) != row.text)):
                t[lang] = row.text
                n += 1
    if own and n:
        _save(d, form)
    return n


def translate_draft(db: Session, d: Path) -> dict[str, Any]:
    """Memory first, then the local model for what is left (batched per language). Machine wording is remembered
    as "machine" (a later human edit replaces it) and listed in form.json `machine_text` for the review screen."""
    from .. import mt

    form = _load(d)
    stats: dict[str, Any] = {"from_memory": fill_from_memory(db, d, form), "machine": 0, "remaining": 0,
                             "model_installed": mt.available()}
    machine = form.setdefault("machine_text", {})
    for lang in TARGETS:
        todo = sorted({t["en"] for t in _texts(form) if _missing(t, lang)})
        if todo and stats["model_installed"]:
            done = dict(zip(todo, mt.translate(todo, lang)))
            for t in _texts(form):
                if _missing(t, lang) and done.get(t["en"]):
                    t[lang] = done[t["en"]]
                    stats["machine"] += 1
            for en, text in done.items():
                if text:
                    remember(db, en, lang, text, "machine")
                    machine.setdefault(lang, [])
                    if key(en) not in machine[lang]:
                        machine[lang].append(key(en))
        stats["remaining"] += sum(1 for t in _texts(form) if _missing(t, lang))
    _save(d, form)
    return stats


def remember_field(db: Session, d: Path, f: dict[str, Any], patch: dict[str, Any], user_id: int | None) -> None:
    """A supervisor's wording in the review screen becomes the memory's (human) translation; that text is no
    longer a machine draft."""
    edited: list[str] = []
    for k in ("label", "prompts"):
        for lang in TARGETS:
            if lang in (patch.get(k) or {}):
                remember(db, f.get(k, {}).get("en", ""), lang, patch[k][lang], "human", user_id)
                edited.append((f.get(k, {}).get("en", ""), lang))  # type: ignore[arg-type]
    for o in patch.get("options") or []:
        en = (o.get("label") or {}).get("en", "")
        for lang in TARGETS:
            if (o.get("label") or {}).get(lang):
                remember(db, en, lang, o["label"][lang], "human", user_id)
                edited.append((en, lang))  # type: ignore[arg-type]
    if edited:
        form = _load(d)
        machine = form.get("machine_text", {})
        for en, lang in edited:  # type: ignore[misc]
            if key(en) in machine.get(lang, []):
                machine[lang].remove(key(en))
        _save(d, form)
