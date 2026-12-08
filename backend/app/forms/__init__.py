"""Form definition loader.

A questionnaire is generated from a form PDF (see app/pdfform): `form.json` (questions), `layout.json` (where each
answer goes on that PDF) and `template.pdf` (the PDF itself), in one folder per form version. The form library
(registry.py) keeps many forms and versions; each interview and record is pinned to one version.

Which version the code below works on is a *scope* (a context variable): the WebSocket session and every record
route enter the scope of their record's form (`form_scope`), so `load_form()`, `fields()`, validation, scoring and
PDF filling all follow that record without passing the form around. Outside any scope: the default form (the
latest published CBAC, or the built-in one).
"""
from __future__ import annotations

import copy
import json
import os
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterator

FORMS_DIR = Path(__file__).resolve().parent
BUNDLED_DIR = FORMS_DIR / "active"
I18N_DIR = FORMS_DIR.parent / "i18n"
LANGS = ("mr", "hi", "en")
DONE_STATUSES = frozenset({"ok", "manual", "prefilled", "skipped", "edited", "reviewed"})

_SCOPE: ContextVar[Path | None] = ContextVar("janvaani_form_dir", default=None)
_DEFAULT: list[Path | None] = [None]  # the default form's folder, set by the registry (None = legacy lookup)


def store_dir() -> Path:
    return Path(os.environ.get("FORM_STORE") or FORMS_DIR.parents[1] / "data" / "forms")


def set_default_dir(path: Path | None) -> None:
    _DEFAULT[0] = path


def use_form_dir(path: Path | None) -> None:
    """Enter a form version's scope for the rest of this request / task (and the tasks it starts)."""
    _SCOPE.set(path)


@contextmanager
def form_scope(path: Path | None) -> Iterator[None]:
    token = _SCOPE.set(path)
    try:
        yield
    finally:
        _SCOPE.reset(token)


def active_dir() -> Path:
    d = _SCOPE.get() or _DEFAULT[0]
    if d is not None:
        return d
    uploaded = store_dir() / "active"  # layout before the form library (still read when no registry is set up)
    return uploaded if (uploaded / "form.json").exists() else BUNDLED_DIR


def form_key() -> str:
    """Cache key of the form in scope: its folder (a published version's files never change)."""
    return str(active_dir())


def template_path() -> Path:
    return active_dir() / "template.pdf"


def load_layout() -> dict[str, Any]:
    """Fill coordinates, with optional hand calibration from overrides.json merged per field
    ({"field_id": {"rect": [...]}} replaces keys; {"_shift": {"field_id": [dx, dy]}} nudges everything of a field)."""
    d = active_dir()
    layout = json.loads((d / "layout.json").read_text(encoding="utf-8"))
    ov_path = d / "overrides.json"
    if ov_path.exists():
        ov = json.loads(ov_path.read_text(encoding="utf-8"))
        for fid, shift in ov.pop("_shift", {}).items():
            if fid in layout:
                layout[fid] = _shifted(layout[fid], *shift)
        for fid, patch in ov.items():
            layout.setdefault(fid, {}).update(patch)
    from .groups import expand_layout

    return expand_layout(layout, load_form())


def _shifted(obj: Any, dx: float, dy: float) -> Any:
    if isinstance(obj, list) and len(obj) == 4 and all(isinstance(v, (int, float)) for v in obj):
        return [obj[0] + dx, obj[1] + dy, obj[2] + dx, obj[3] + dy]
    if isinstance(obj, list):
        return [_shifted(v, dx, dy) for v in obj]
    if isinstance(obj, dict):
        return {k: (v if k in ("page", "key", "score", "kind", "codes") else _shifted(v, dx, dy)) for k, v in obj.items()}
    return obj


def reload_form() -> None:
    """A form's files changed (ingest, draft edit, publish): drop every cache derived from questionnaires."""
    from .. import dialogue, langdetect, validation

    _load_form.cache_clear()
    validation._record_model.cache_clear()
    validation._adapter.cache_clear()
    dialogue._topic_index.cache_clear()
    langdetect._lexicon.cache_clear()
    from .. import ttscache

    ttscache._allowed_texts.cache_clear()  # the fixed sentences that may be cached follow the new questions


def load_form() -> dict[str, Any]:
    """The questionnaire in scope (see form_scope), with repeating groups expanded into one block per member."""
    return _load_form(form_key())


load_form.cache_clear = reload_form  # type: ignore[attr-defined]  # older callers / tests


@lru_cache(maxsize=16)
def _load_form(key: str) -> dict[str, Any]:
    path = Path(key) / "form.json"
    if not path.exists():
        raise RuntimeError("No form generated yet: run `python -m app.pdfform ingest` (reads the official PDF).")
    raw = json.loads(path.read_text(encoding="utf-8"))
    from .groups import expand

    expand(raw)
    sets = raw.get("option_sets", {})
    for f in raw["fields"]:
        if "options_ref" in f:
            f["options"] = copy.deepcopy(sets[f["options_ref"]])
            for opt in f["options"]:
                if "score_map" in f:
                    opt["score"] = f["score_map"].get(opt["value"], 0)
                extra = f.get("extra_synonyms", {}).get(opt["value"], {})
                for lang, words in extra.items():
                    opt["synonyms"].setdefault(lang, []).extend(words)
    raw["by_id"] = {f["id"]: f for f in raw["fields"]}
    _upgrade_legacy(raw)
    return raw


# Forms generated before rules became declarative (and uploads stored then) are upgraded on load, so every code
# path reads only the generic keys: bands_by, kind, scoring.enabled / scoring.actions.
_LEGACY_KINDS = {"name": "person_name", "asha_name": "person_name", "mpw_anm_name": "person_name",
                 "village": "place", "sub_centre": "facility", "phc": "facility", "address": "address"}


def _upgrade_legacy(raw: dict[str, Any]) -> None:
    by_id = raw["by_id"]
    for f in raw["fields"]:
        if f.get("bands_by_sex") and "bands_by" not in f and "sex" in by_id:
            f["bands_by"] = {"field": "sex", "bands": f["bands_by_sex"]}
        if f["type"] == "text" and "kind" not in f and f["id"] in _LEGACY_KINDS:
            f["kind"] = _LEGACY_KINDS[f["id"]]
    sc = raw.setdefault("scoring", {})
    scored = any(f.get("scored") for f in raw["fields"])
    if "actions" not in sc and raw.get("form_id") == "cbac":
        from ..pdfform.build import load_lexicon  # the CBAC lexicon carries the CBAC referral rules

        sc.setdefault("high_risk_above", 4)
        sc["actions"] = [a for a in load_lexicon().get("scoring", {}).get("actions", [])]
    sc.setdefault("enabled", scored or bool(sc.get("actions")))


def field(field_id: str) -> dict[str, Any]:
    return load_form()["by_id"][field_id]


def fields() -> list[dict[str, Any]]:
    return load_form()["fields"]


@lru_cache(maxsize=8)
def phrases(lang: str) -> dict[str, str]:
    lang = lang if (I18N_DIR / f"{lang}.json").exists() else "en"
    return json.loads((I18N_DIR / f"{lang}.json").read_text(encoding="utf-8"))


def phrase(lang: str, key: str, **kw: Any) -> str:
    text = phrases(lang).get(key) or phrases("en").get(key, key)
    try:
        return text.format(**kw)
    except (KeyError, IndexError):
        return text


def _empty(v: Any) -> bool:
    return v is None or v == "" or v == []


def condition_met(cond: dict[str, Any] | None, answers: dict[str, Any]) -> bool:
    """Declarative condition from the form: {"field", "equals" | "not_equals" | "in" | "gte" | "lte" | "answered"},
    combined with {"all": [...]}, {"any": [...]}, {"not": {...}}. An unanswered field never satisfies a comparison."""
    if not cond:
        return True
    if "all" in cond:
        return all(condition_met(c, answers) for c in cond["all"])
    if "any" in cond:
        return any(condition_met(c, answers) for c in cond["any"])
    if "not" in cond:
        return not condition_met(cond["not"], answers)
    v = answers.get(cond["field"])
    if "answered" in cond:
        return (not _empty(v)) == bool(cond["answered"])
    if _empty(v):
        return False
    if "equals" in cond:
        return v == cond["equals"]
    if "not_equals" in cond:
        return v != cond["not_equals"]
    if "in" in cond:
        return v in cond["in"]
    try:
        if "gte" in cond and not float(v) >= float(cond["gte"]):
            return False
        if "lte" in cond and not float(v) <= float(cond["lte"]):
            return False
    except (TypeError, ValueError):
        return False
    return True


def condition_fields(cond: dict[str, Any] | None) -> set[str]:
    if not cond:
        return set()
    if "field" in cond:
        return {cond["field"]}
    return set().union(*(condition_fields(c) for c in cond.get("all", []) + cond.get("any", [])
                         + ([cond["not"]] if "not" in cond else [])))


def describe_condition(cond: dict[str, Any] | None, lang: str = "en", by_id: dict[str, Any] | None = None) -> str:
    """'Sex = Female', 'Age ≥ 18', 'A and B' — for the supervisor's form view and validation messages."""
    if not cond:
        return ""
    if "all" in cond or "any" in cond:
        joiner = " and " if "all" in cond else " or "
        return joiner.join(describe_condition(c, lang, by_id) for c in cond.get("all", cond.get("any", [])))
    if "not" in cond:
        return f"not ({describe_condition(cond['not'], lang, by_id)})"
    f = (by_id if by_id is not None else load_form()["by_id"]).get(cond["field"], {})
    label = f.get("label", {}).get(lang) or f.get("label", {}).get("en") or cond["field"]
    opt = lambda v: next((o["label"].get(lang) or o["label"]["en"] for o in f.get("options", [])  # noqa: E731
                          if o["value"] == v), str(v))
    if "equals" in cond:
        return f"{label} = {opt(cond['equals'])}"
    if "not_equals" in cond:
        return f"{label} ≠ {opt(cond['not_equals'])}"
    if "in" in cond:
        return f"{label} = " + " / ".join(opt(v) for v in cond["in"])
    if "answered" in cond:
        return f"{label} answered" if cond["answered"] else f"{label} not answered"
    parts = ([f"≥ {cond['gte']}"] if "gte" in cond else []) + ([f"≤ {cond['lte']}"] if "lte" in cond else [])
    return f"{label} " + " and ".join(parts)


def applies(f: dict[str, Any], answers: dict[str, Any]) -> bool:
    return condition_met(f.get("applies_if"), answers)


def band_for(bands: list[dict[str, Any]] | None, value: Any) -> dict[str, Any] | None:
    """First band (in order) whose min..max contains a number; bands may give only "max" (ascending)."""
    if not bands or isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return next((b for b in bands if b.get("min", float("-inf")) <= value <= b.get("max", float("inf"))), None)


def bands_of(f: dict[str, Any], answers: dict[str, Any]) -> list[dict[str, Any]] | None:
    """A field's score bands: fixed ("bands"), or chosen by another answer ("bands_by": {"field", "bands": {v: [...]}})."""
    by = f.get("bands_by")
    if by:
        return by["bands"].get(answers.get(by["field"])) if answers.get(by["field"]) is not None else None
    return f.get("bands")


def derived_value(f: dict[str, Any], answers: dict[str, Any]) -> Any:
    """Value of a derived field: the score of the band its source answer falls in (e.g. age 52 -> A1 score 2)."""
    band = band_for(f.get("bands"), answers.get(f.get("derived_from", "")))
    return band["score"] if band else None


def apply_rules(answers: dict[str, Any], meta: dict[str, Any] | None = None) -> list[str]:
    """After any change: recompute derived fields and drop answers whose condition is now false (e.g. a women-only
    section once sex is recorded as male). Only drops when every field the condition reads is answered. Returns the
    dropped field ids."""
    dropped = []
    for f in fields():
        cond = f.get("applies_if")
        if cond and f["id"] in answers and all(not _empty(answers.get(c)) for c in condition_fields(cond)) \
                and not condition_met(cond, answers):
            answers.pop(f["id"], None)
            if meta is not None:
                meta.pop(f["id"], None)
            dropped.append(f["id"])
    for f in fields():
        if f["type"] == "derived":
            v = derived_value(f, answers)
            if v is None:
                answers.pop(f["id"], None)
            else:
                answers[f["id"]] = v
        elif f["type"] == "auto":  # e.g. a member's serial number on the household schedule: written, never asked
            if f.get("auto") == "member_index" and f.get("member") and applies(f, answers):
                answers[f["id"]] = f["member"]
            else:
                answers.pop(f["id"], None)
    return dropped


COMPUTED = ("derived", "auto")  # filled by code from other answers, never asked


def askable(f: dict[str, Any]) -> bool:
    return f["type"] not in COMPUTED


def applicable_fields(answers: dict[str, Any]) -> list[dict[str, Any]]:
    """Questions that count for progress: asked (non-derived) and applicable (their applies_if holds)."""
    return [f for f in fields() if askable(f) and applies(f, answers)]


def b2_fields_to_clear(answers: dict[str, Any], meta: dict[str, Any]) -> tuple[str, ...]:
    return tuple(f["id"] for f in fields() if f["section"] == "B2" and (f["id"] in answers or f["id"] in meta))


def prefill_values(user: dict[str, Any] | None) -> dict[str, Any]:
    user = user or {}
    out: dict[str, Any] = {}
    for f in fields():
        src = f.get("prefill")
        if src == "today":
            out[f["id"]] = date.today().isoformat()
        elif src and src.startswith("user."):
            val = user.get(src.split(".", 1)[1])
            if val:
                out[f["id"]] = val
    return out


def display_name(answers: dict[str, Any]) -> str | None:
    """The respondent's name for lists: the first person-name question that is not prefilled from the worker profile."""
    f = next((f for f in fields() if f.get("kind") == "person_name" and not f.get("prefill")
              and answers.get(f["id"])), None)
    return answers[f["id"]] if f else None


def public_form() -> dict[str, Any]:
    """Form JSON for the frontend (no internal lookup table)."""
    form = load_form()
    return {k: v for k, v in form.items() if k != "by_id"}
