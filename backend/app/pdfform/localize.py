"""Marathi / Hindi / English wording for an uploaded form: one-time translation by the supervisor.

A form PDF may be printed in English, Marathi or Hindi (or a mix). The build always keeps the printed wording in the
"en" slot of every text (the stored questionnaire's canonical key), copied into the other slots. Here each text's
*source language* is told from its script: Latin = English, Devanagari = the form's Devanagari language
(`deva_lang`: Marathi or Hindi, detected from the wording at upload; the supervisor can change it). A text is
"missing" in a language when that slot is empty or still a copy of the source wording.

When the supervisor translates a draft, every missing text is filled, in this order:
  1. translation memory (DB table translation_memory): wording translated before, by a supervisor ("human"), from
     the CBAC lexicon ("lexicon") or an earlier machine draft ("machine"). Seen once, never translated again.
  2. the local IndicTrans2 models (app/mt.py), when installed: any direction between en, hi and mr, on this server.
  3. Groq (formai.py), when a key is set and FORM_AI is on: only the blank form's wording is sent, never answers.
  4. otherwise the slot keeps the source wording and the review screen counts it as untranslated, to type.
Machine wording is marked for review; nothing the supervisor typed is ever overwritten, and a published version
never changes. Whatever the supervisor types goes into the memory, so the next form starts better.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Iterator

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..forms import LANGS, reload_form

TARGETS = [lang for lang in LANGS if lang != "en"]
DEVA = re.compile(r"[ऀ-ॿ]")
TIME_BUDGET_S = 200.0  # one translate call stays well inside the proxy's 300 s; a second call resumes from memory

_MR_HINTS = set("आहे आहेत नाही आणि व किंवा च्या चे ची चा करा कोणते कोणती काय तुमचे तुमच्या येथे पत्ता वर्षे".split())
_HI_HINTS = set("है हैं नहीं और एवं तथा या के की का में से को लिए हेतु करें कौन क्या आपका आपके यहाँ पता वर्ष".split())


def key(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip().casefold()[:400]


# ------------------------------------------------------------------ source language
def deva_lang_of(texts: list[str]) -> str:
    """Marathi or Hindi, for Devanagari wording: marker words vote (ळ is Marathi only). A tie is Marathi."""
    mr = hi = 0
    for t in texts:
        words = re.findall(r"[ऀ-ॿ]+", t)
        mr += sum(w in _MR_HINTS for w in words) + t.count("ळ")
        hi += sum(w in _HI_HINTS for w in words)
    return "hi" if hi > mr else "mr"


def detect_source(form: dict[str, Any]) -> dict[str, str]:
    """{source_lang, deva_lang} of a form, from the printed wording kept in the "en" slots."""
    printed = [t.get("en", "") for t in _texts(form) if t.get("en")]
    deva = [s for s in printed if DEVA.search(s)]
    deva_lang = deva_lang_of(deva) if deva else "mr"
    return {"source_lang": deva_lang if len(deva) > len(printed) / 2 else "en", "deva_lang": deva_lang}


def ensure_source(form: dict[str, Any]) -> dict[str, Any]:
    if form.get("source_lang") not in LANGS or form.get("deva_lang") not in TARGETS:
        form.update(detect_source(form))
    return form


def source_of(t: dict[str, str], form: dict[str, Any]) -> tuple[str, str]:
    """(language, wording) a text was printed in."""
    en = t.get("en", "")
    deva = form.get("deva_lang") or "mr"
    if en and not DEVA.search(en):
        if is_machine(form, t, "en") and DEVA.search(t.get(deva) or ""):
            return deva, t[deva]  # the English was machine-made from the printed Devanagari wording
        return "en", en
    return deva, en


def missing(t: dict[str, str], lang: str, form: dict[str, Any]) -> bool:
    src_lang, src = source_of(t, form)
    if not src or lang == src_lang:
        return False
    have = (t.get(lang) or "").strip()
    if not have or have == src.strip():
        return True
    # Marathi and Hindi share a script: a slot holding the other one's wording is a copy, not a translation.
    other = next((x for x in TARGETS if x != lang), None) if lang in TARGETS else None
    return bool(other) and lang != form.get("deva_lang") and have == (t.get(other) or "").strip()


def missing_langs(t: dict[str, str] | None, form: dict[str, Any]) -> list[str]:
    return [lang for lang in LANGS if t and missing(t, lang, form)]


# ------------------------------------------------------------------ translation memory
def _tm():
    from ..db import TranslationMemory

    return TranslationMemory


def _row(db: Session, text: str, lang: str):
    TM = _tm()
    return db.scalars(select(TM).where(TM.source == key(text), TM.lang == lang)).first()


def lookup(db: Session, text: str, lang: str) -> str | None:
    row = _row(db, text, lang)
    return row.text if row else None


def remember(db: Session, source: str, lang: str, text: str, origin: str, user_id: int | None = None,
             commit: bool = True) -> None:
    """Store a translation of `source` (any language) into `lang`. Human wording always wins; a machine or lexicon
    text never overwrites a human one."""
    text = (text or "").strip()
    if not source or not text or lang not in LANGS or key(text) == key(source):
        return
    TM = _tm()
    row = db.scalars(select(TM).where(TM.source == key(source), TM.lang == lang)).first()
    if row is None:
        db.add(TM(source=key(source), lang=lang, text=text, origin=origin, approved_by=user_id))
    elif origin == "human" or row.origin != "human":
        row.text, row.origin, row.approved_by = text, origin, user_id
    if commit:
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


# ------------------------------------------------------------------ the draft's texts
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


def _load(d: Path) -> dict[str, Any]:
    return ensure_source(json.loads((d / "form.json").read_text(encoding="utf-8")))


def _save(d: Path, form: dict[str, Any]) -> None:
    (d / "form.json").write_text(json.dumps(form, ensure_ascii=False, indent=1), encoding="utf-8")
    reload_form()


def set_source(d: Path, lang: str) -> dict[str, Any]:
    """The supervisor says which language the PDF is printed in (Marathi / Hindi decides Devanagari wording)."""
    form = _load(d)
    form["source_lang"] = lang
    if lang in TARGETS:
        form["deva_lang"] = lang
    _save(d, form)
    return form


def fill_from_memory(db: Session, d: Path, form: dict[str, Any] | None = None, fresh: bool = False) -> int:
    """Put remembered wording into every missing text of the draft in folder d. On a fresh upload (`fresh`) a
    supervisor's own wording also replaces what the build borrowed from the lexicon for the same source text.
    Returns how many texts were filled."""
    seed_from_lexicon(db)
    own = form is None
    form = form if form is not None else _load(d)
    ensure_source(form)
    n = 0
    for t in _texts(form):
        src_lang, src = source_of(t, form)
        need = {lang for lang in LANGS if missing(t, lang, form)}  # before any slot of this text changes
        for lang in LANGS:
            if lang == src_lang or not src:
                continue
            row = _row(db, src, lang)
            if row and (lang in need or (fresh and row.origin == "human" and t.get(lang) != row.text)):
                t[lang] = row.text
                n += 1
    if own:
        _save(d, form)  # also stores the detected source language
    return n


def _machine(form: dict[str, Any], lang: str, text: str) -> None:
    """Mark machine wording by its own text, so the mark survives the source wording moving to its own slot."""
    marks = form.setdefault("machine_text", {}).setdefault(lang, [])
    if key(text) not in marks:
        marks.append(key(text))


def is_machine(form: dict[str, Any], t: dict[str, str], lang: str) -> bool:
    return bool(t.get(lang)) and key(t[lang]) in (form.get("machine_text") or {}).get(lang, [])


def translate_draft(db: Session, d: Path, translator=None) -> dict[str, Any]:
    """Fill every missing text: memory, then the local IndicTrans2 models (any direction, on this server).
    `translator(texts, src, tgt, deadline) -> {text: translation}` replaces the local model (tests)."""
    from .. import mt

    form = _load(d)
    stats: dict[str, Any] = {"from_memory": fill_from_memory(db, d, form), "machine": 0, "remaining": 0,
                             "model_installed": mt.available(),
                             "source_lang": form["source_lang"], "deva_lang": form["deva_lang"]}
    if translator is None:
        from .formai import groq_translator

        chain = [t for t in (_local_translator if stats["model_installed"] else None, groq_translator()) if t]
        stats["ai"] = len(chain) > (1 if stats["model_installed"] else 0)
        translator = _chain(chain) if chain else None
    deadline = time.monotonic() + TIME_BUDGET_S

    # What each text needs is decided once, up front: filling a Devanagari text's English turns it English-source.
    plan: list[tuple[dict[str, str], str, str, list[str]]] = []
    for t in _texts(form):
        s_lang, src = source_of(t, form)
        if src and s_lang != "en" and not (t.get(s_lang) or "").strip():
            t[s_lang] = src  # the printed wording also sits in its own language's slot
        need = missing_langs(t, form)
        if need:
            plan.append((t, s_lang, src, need))

    for src_lang in ("en", *TARGETS):
        for lang in LANGS:
            if lang == src_lang:
                continue
            todo = sorted({src for _, s_lang, src, need in plan if s_lang == src_lang and lang in need})
            if not todo:
                continue
            done: dict[str, str] = {}
            if translator is not None and time.monotonic() < deadline:
                done = dict(translator(todo, src_lang, lang, deadline))
            for src, text in done.items():
                remember(db, src, lang, text, "machine", commit=False)
            db.commit()
            for t, s_lang, src, need in plan:
                if s_lang == src_lang and lang in need and done.get(src):
                    t[lang] = done[src]
                    _machine(form, lang, done[src])
                    stats["machine"] += 1
    stats["remaining"] = sum(1 for t in _texts(form) if missing_langs(t, form))
    _save(d, form)
    return stats


def _chain(translators: list) -> Any:
    """Each translator in turn, for what the ones before it could not translate."""
    def run(texts: list[str], src: str, tgt: str, deadline: float) -> dict[str, str]:
        done: dict[str, str] = {}
        for tr in translators:
            left = [x for x in texts if x not in done]
            if not left or time.monotonic() >= deadline:
                break
            done.update({k: v for k, v in tr(left, src, tgt, deadline).items() if v})
        return done
    return run


def _local_translator(texts: list[str], src: str, tgt: str, deadline: float) -> dict[str, str]:
    from .. import mt

    return {x: tr for x, tr in zip(texts, mt.translate(texts, src, tgt)) if tr}


def remember_field(db: Session, d: Path, f: dict[str, Any], patch: dict[str, Any], user_id: int | None) -> None:
    """A supervisor's wording in the review screen becomes the memory's (human) translation of the printed wording;
    that text is no longer a machine draft (saving it is the supervisor's approval)."""
    form = _load(d)
    edited = False
    pairs: list[tuple[dict[str, str], dict[str, str]]] = [(f.get(k, {}), patch.get(k) or {}) for k in ("label", "prompts")]
    pairs += [(o.get("label", {}), (o.get("label") or {})) for o in patch.get("options") or []]
    for stored, typed in pairs:
        src_lang, src = source_of(stored, form)
        for lang, text in typed.items():
            if lang in LANGS and lang != src_lang and text:
                remember(db, src, lang, text, "human", user_id, commit=False)
            marks = (form.get("machine_text") or {}).get(lang, [])
            if text and key(text) in marks:
                marks.remove(key(text))
                edited = True
    db.commit()
    if edited:
        _save(d, form)
