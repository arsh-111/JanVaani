"""AI help for a newly read form (supervisor only): Groq tidies the questions the PDF reader found and translates
the form's wording. Only a *blank* form's text is sent: never answers, names or transcripts.

What stays deterministic: where each answer goes on the page, scores, conditions and question ids (analyze.py /
build.py). What the model may suggest, per question, and the check each suggestion must pass before it is applied:
  - junk (a heading, an instruction, "Signature"...)  -> switched off with Include, never deleted; not for scored
                                                         questions or one another question depends on
  - a cleaned label                                   -> every word must already be in the PDF's own label
  - the answer type / kind of a free-text question    -> only from the types a typed answer box can hold
  - natural spoken questions (en / hi / mr)           -> marked machine wording, for the supervisor to check
  - Hindi / Marathi labels and option labels          -> only into empty slots, marked machine wording
  - "answered by the interviewer"                     -> a suggestion, as from the upload's label rules
Nothing the supervisor edited is touched; published versions never change. Without a Groq key, with AI_MODE=mock,
FORM_AI=off or on any error the form stays as the reader built it.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Callable

import httpx

from ..config import settings
from .localize import _load, _machine, _save, missing

log = logging.getLogger("JanVaani.formai")

GROQ_URL = "https://api.groq.com/openai/v1"
TEXT_TYPES = ("text", "int", "number", "date", "phone", "pincode", "email", "identifier")
KINDS = ("person_name", "place", "facility", "address", "text")
PAGE_BATCH = 25  # questions per request: keeps each reply well under the output limit
_PUNCT = str.maketrans({c: " " for c in "!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~।॥…“”‘’"})
_DEVA = re.compile(r"[ऀ-ॿ]")

Ask = Callable[[str, str, dict[str, Any], str, float], dict[str, Any] | None]


def model() -> str:
    return os.environ.get("GROQ_FORM_MODEL", "openai/gpt-oss-120b")


def enabled() -> bool:
    return (not settings.mock and bool(settings.groq_api_key)
            and os.environ.get("FORM_AI", "on").lower() not in ("off", "0", "false", "no"))


def _groq(system: str, user: str, schema: dict[str, Any], name: str, timeout: float) -> dict[str, Any] | None:
    """One strict-JSON chat call to Groq; plain JSON mode if the model has no strict schemas. None on any failure."""
    body: dict[str, Any] = {"model": model(), "temperature": 0, "max_completion_tokens": 8000,
                            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                            "response_format": {"type": "json_schema",
                                                "json_schema": {"name": name, "strict": True, "schema": schema}}}
    if model().startswith("openai/gpt-oss"):
        body.update(reasoning_effort="low", include_reasoning=False)
    try:
        with httpx.Client(base_url=GROQ_URL, timeout=httpx.Timeout(timeout, connect=5.0),
                          headers={"Authorization": f"Bearer {settings.groq_api_key}"}) as c:
            r = c.post("/chat/completions", json=body)
            if r.status_code == 400 and "response_format" in r.text:
                body["response_format"] = {"type": "json_object"}
                r = c.post("/chat/completions", json=body)
            r.raise_for_status()
            return json.loads(r.json()["choices"][0]["message"]["content"] or "{}")
    except (httpx.HTTPError, ValueError, KeyError, IndexError) as e:
        log.warning("form AI call failed: %s", type(e).__name__)  # never the form's text
        return None


# ------------------------------------------------------------------ tidy the questions
TIDY_SYSTEM = (
    "You review questions read automatically from a printed government form (India; English, Hindi or Marathi). "
    "For every item return: keep=false only for text that is not a question to fill in (a heading, an instruction, "
    "a signature or office-use line, page furniture), with a short reason; label: the item's label cleaned of "
    "numbering, stray symbols and OCR noise, using ONLY words already in the given label (never new words); "
    "type: for a free-text item the kind of answer (text, int, number, date, phone, pincode, email, identifier), "
    "else repeat the given type; kind: for text answers person_name, place, facility, address or text; "
    "prompt_en / prompt_hi / prompt_mr: how a health worker would ask it aloud, short and natural, in English, "
    "Hindi and Marathi (Devanagari); label_hi / label_mr: the label in Hindi and Marathi; options: for each given "
    "option value its Hindi and Marathi label; worker=true when the interviewer answers it about themselves or the "
    "visit (their name, badge, district, date of survey), not the person interviewed. Never add items or options."
)

TIDY_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["items"],
    "properties": {"items": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["id", "keep", "reason", "label", "type", "kind", "prompt_en", "prompt_hi", "prompt_mr",
                     "label_hi", "label_mr", "worker", "options"],
        "properties": {
            "id": {"type": "string"}, "keep": {"type": "boolean"}, "reason": {"type": "string"},
            "label": {"type": "string"}, "type": {"type": "string"}, "kind": {"type": "string"},
            "prompt_en": {"type": "string"}, "prompt_hi": {"type": "string"}, "prompt_mr": {"type": "string"},
            "label_hi": {"type": "string"}, "label_mr": {"type": "string"}, "worker": {"type": "boolean"},
            "options": {"type": "array", "items": {
                "type": "object", "additionalProperties": False, "required": ["value", "hi", "mr"],
                "properties": {"value": {"type": "string"}, "hi": {"type": "string"}, "mr": {"type": "string"}}}},
        }}}},
}


def words(text: str) -> list[str]:
    return str(text or "").lower().translate(_PUNCT).split()


def grounded(new: str, source: str) -> bool:
    """Every word of the cleaned label is already in the PDF's label (nothing invented)."""
    have = set(words(source))
    got = words(new)
    return bool(got) and all(w in have for w in got)


def _item(f: dict[str, Any], sections: dict[str, str]) -> dict[str, Any]:
    return {"id": f["id"], "label": (f.get("pdf") or {}).get("label") or f["label"].get("en", ""),
            "type": f["type"], "scored": bool(f.get("scored")), "section": sections.get(f["section"], ""),
            "options": [{"value": o["value"], "label": o.get("label", {}).get("en", "")} for o in f.get("options", [])]}


def _open(f: dict[str, Any]) -> bool:
    """A question the AI may look at: from the PDF, not typed or edited by the supervisor, still a draft."""
    return not (f.get("added") or f.get("human") or f.get("ai"))


def tidy_draft(d: Path, ask: Ask | None = None, deadline_s: float = 60.0) -> dict[str, Any]:
    """Ask the model about every open question of the draft in folder d, page by page, and apply what passes the
    checks. Returns counts for the screen."""
    from .store import _blocked_by

    ask = ask or _groq
    form = _load(d)
    sections = {s["id"]: (s.get("title") or {}).get("en", "") for s in form.get("sections", [])}
    todo = [f for f in form["fields"] if _open(f) and f["type"] not in ("derived", "auto")]
    stats = {"asked": 0, "dropped": 0, "relabelled": 0, "retyped": 0, "prompts": 0, "translated": 0, "worker": 0,
             "rejected": 0, "failed": False}
    end = time.monotonic() + deadline_s
    by_id = {f["id"]: f for f in form["fields"]}
    for i in range(0, len(todo), PAGE_BATCH):
        left = end - time.monotonic()
        if left < 3:
            stats["failed"] = True
            break
        batch = [_item(f, sections) for f in todo[i:i + PAGE_BATCH]]
        out = ask(TIDY_SYSTEM, json.dumps({"form": (form.get("title") or {}).get("en", ""), "items": batch},
                                          ensure_ascii=False), TIDY_SCHEMA, "form_questions", min(left, 45.0))
        if not isinstance(out, dict) or not isinstance(out.get("items"), list):
            stats["failed"] = True
            break
        sent = {b["id"] for b in batch}
        for r in out["items"]:
            f = by_id.get(r.get("id")) if isinstance(r, dict) else None
            if f is None or f["id"] not in sent:
                stats["rejected"] += 1  # an item that was not asked about: invented
                continue
            stats["asked"] += 1
            _apply(form, f, r, stats, lambda fid: _blocked_by(form, {fid}) is not None)
    _save(d, form)
    log.info("form AI tidy: %s", {k: v for k, v in stats.items()})
    return stats


def _apply(form: dict[str, Any], f: dict[str, Any], r: dict[str, Any], stats: dict[str, Any],
           needed: Callable[[str], bool]) -> None:
    f["ai"] = True
    if r.get("keep") is False and not f.get("scored") and not needed(f["id"]):
        f["excluded"] = True
        f["ai_note"] = str(r.get("reason") or "")[:120]
        stats["dropped"] += 1
        return
    source = (f.get("pdf") or {}).get("label") or f["label"].get("en", "")
    label = " ".join(str(r.get("label") or "").split())[:200]
    if label and label != f["label"].get("en") and grounded(label, source):
        old = f["label"].get("en")
        for lang, text in list(f["label"].items()):
            if text == old:  # every slot that still holds the printed wording
                f["label"][lang] = label
        stats["relabelled"] += 1
    elif label and not grounded(label, source):
        stats["rejected"] += 1
    if (f["type"] in TEXT_TYPES and not f.get("options") and not f.get("prefill")
            and r.get("type") in TEXT_TYPES and r.get("type") != f["type"]):
        f["type"] = r["type"]
        f.pop("validation", None)
        if f["type"] != "text":
            f.pop("kind", None)
        stats["retyped"] += 1
    if f["type"] == "text" and r.get("kind") in KINDS:
        f["kind"] = r["kind"]
    for lang, key in (("en", "prompt_en"), ("hi", "prompt_hi"), ("mr", "prompt_mr")):
        text = " ".join(str(r.get(key) or "").split())[:200]
        if text and _script_ok(text, lang):
            f.setdefault("prompts", {})[lang] = text
            _machine(form, lang, text)
            stats["prompts"] += 1
    for lang in ("hi", "mr"):
        text = " ".join(str(r.get(f"label_{lang}") or "").split())[:200]
        if text and _script_ok(text, lang) and missing(f["label"], lang, form):
            f["label"][lang] = text
            _machine(form, lang, text)
            stats["translated"] += 1
    known = {o["value"]: o for o in f.get("options", [])}
    for o in r.get("options") or []:
        opt = known.get(o.get("value")) if isinstance(o, dict) else None
        if opt is None:
            continue  # options never added
        for lang in ("hi", "mr"):
            text = " ".join(str(o.get(lang) or "").split())[:120]
            if text and _script_ok(text, lang) and missing(opt.setdefault("label", {}), lang, form):
                opt["label"][lang] = text
                _machine(form, lang, text)
                stats["translated"] += 1
    if r.get("worker") is True and not f.get("scored") and not f.get("answered_by"):
        f["answered_by"], f["worker_suggested"] = "worker", True
        stats["worker"] += 1


def _script_ok(text: str, lang: str) -> bool:
    """Hindi / Marathi in Devanagari, English in Latin script: a reply in the wrong language is not used."""
    deva = bool(_DEVA.search(text))
    return deva if lang in ("hi", "mr") else not deva


# ------------------------------------------------------------------ translate missing wording
TRANSLATE_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["items"],
    "properties": {"items": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["i", "text"],
        "properties": {"i": {"type": "integer"}, "text": {"type": "string"}}}}},
}
NAMES = {"en": "English", "hi": "Hindi", "mr": "Marathi"}


def groq_translator(ask: Ask | None = None) -> Callable[[list[str], str, str, float], dict[str, str]] | None:
    """`translator(texts, src, tgt, deadline)` for localize.translate_draft, or None when form AI is off."""
    if ask is None and not enabled():
        return None
    ask = ask or _groq

    def translate(texts: list[str], src: str, tgt: str, deadline: float) -> dict[str, str]:
        done: dict[str, str] = {}
        system = (f"Translate each item of a government health form from {NAMES[src]} to {NAMES[tgt]}"
                  f"{' (Devanagari)' if tgt != 'en' else ''}. Keep it short and plain, as printed on a form. "
                  'Reply {"items":[{"i":<index>,"text":"<translation>"}]} with every index.')
        for start in range(0, len(texts), 40):
            left = deadline - time.monotonic()
            if left < 3:
                break
            chunk = texts[start:start + 40]
            out = ask(system, json.dumps([{"i": i, "text": t} for i, t in enumerate(chunk)], ensure_ascii=False),
                      TRANSLATE_SCHEMA, "translations", min(left, 45.0))
            if not isinstance(out, dict):
                break
            for it in out.get("items") or []:
                i, text = (it.get("i"), " ".join(str(it.get("text") or "").split())) if isinstance(it, dict) else (None, "")
                if isinstance(i, int) and 0 <= i < len(chunk) and text and len(text) <= 300 and _script_ok(text, tgt):
                    done[chunk[i]] = text
        return done

    return translate
