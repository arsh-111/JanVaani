"""Form definition loader.

A questionnaire is generated from a form PDF (see app/pdfform): `form.json` (questions), `layout.json` (where each
answer goes on that PDF) and `template.pdf` (the PDF itself), in one folder per form version. The form library
(registry.py) keeps many forms and versions; each interview and record is pinned to one version.

A loaded version is a `FormSpec` (the questionnaire itself; `db.FormDef` is the form's database row): one
immutable object per version folder, shared by every request (a mutation raises at once instead of silently
changing the form for everyone). The interview, validation, scoring, review and
the record routes take it as an explicit `form` argument.

Older code paths (PDF filling, exports, the form CLI) still read "the form in scope": callers enter it explicitly
with `with form_scope(form):` for the duration of one call. Outside any scope the helpers fall back to the default
form (the latest published CBAC, or the built-in one); `strict_scope()` turns that fallback into an error, which the
tests use to prove that no request path depends on it.
"""
from __future__ import annotations

import copy
import json
import os
import re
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
_STRICT: list[bool] = [False]  # strict_scope(): process-wide (tests drive the app from another thread)


# ------------------------------------------------------------------ immutable form data
class FrozenDict(dict):
    """A dict that refuses changes. A copy (`copy.deepcopy`, `dict(x)`) is an ordinary, mutable dict."""
    __slots__ = ()

    def _refuse(self, *_a: Any, **_k: Any) -> Any:
        raise TypeError("form definitions are read-only: copy before changing (copy.deepcopy)")

    __setitem__ = __delitem__ = clear = pop = popitem = setdefault = update = __ior__ = _refuse  # type: ignore[assignment]

    def __copy__(self) -> dict[str, Any]:
        return dict(self)

    def __deepcopy__(self, memo: dict[int, Any]) -> dict[str, Any]:
        return {k: copy.deepcopy(v, memo) for k, v in self.items()}

    def __reduce__(self) -> Any:
        return (dict, (dict(self),))


class FrozenList(list):
    __slots__ = ()

    def _refuse(self, *_a: Any, **_k: Any) -> Any:
        raise TypeError("form definitions are read-only: copy before changing (copy.deepcopy)")

    __setitem__ = __delitem__ = append = extend = insert = pop = remove = clear = sort = reverse = _refuse  # type: ignore[assignment]
    __iadd__ = __imul__ = _refuse  # type: ignore[assignment]

    def __copy__(self) -> list[Any]:
        return list(self)

    def __deepcopy__(self, memo: dict[int, Any]) -> list[Any]:
        return [copy.deepcopy(v, memo) for v in self]

    def __reduce__(self) -> Any:
        return (list, (list(self),))


def freeze(obj: Any, _seen: dict[int, Any] | None = None) -> Any:
    """Read-only copy of JSON-like data. Shared sub-objects stay shared (by_id points at the same field dicts)."""
    seen = {} if _seen is None else _seen
    if id(obj) in seen:
        return seen[id(obj)]
    if isinstance(obj, dict):
        out: Any = FrozenDict()
        seen[id(obj)] = out
        dict.update(out, {k: freeze(v, seen) for k, v in obj.items()})
        return out
    if isinstance(obj, list):
        out = FrozenList()
        seen[id(obj)] = out
        list.extend(out, [freeze(v, seen) for v in obj])
        return out
    return obj


class FormSpec(FrozenDict):
    """One form version, read-only: the questionnaire JSON (`form["fields"]`, `form["by_id"]`, ...) plus the folder
    it came from (`form.dir`, `form.key`). Passed explicitly to the interview, validation, scoring and review."""
    __slots__ = ("dir",)

    @property
    def key(self) -> str:
        return str(self.dir)

    @property
    def fields(self) -> list[dict[str, Any]]:  # type: ignore[override]
        return self["fields"]

    @property
    def by_id(self) -> dict[str, dict[str, Any]]:
        return self["by_id"]

    def __repr__(self) -> str:
        return f"FormSpec({self.get('form_id')!r}, {self.dir})"

    __hash__ = object.__hash__  # identity: one object per version folder (get_form)

    def __eq__(self, other: object) -> bool:
        return self is other or (dict.__eq__(self, other) if not isinstance(other, FormSpec) else False)


def store_dir() -> Path:
    return Path(os.environ.get("FORM_STORE") or FORMS_DIR.parents[1] / "data" / "forms")


def set_default_dir(path: Path | None) -> None:
    _DEFAULT[0] = path


@contextmanager
def form_scope(form: FormSpec | Path | None) -> Iterator[None]:
    """Run a block on one form version: for code that reads the form in scope (PDF filling, exports, CLI)."""
    token = _SCOPE.set(form.dir if isinstance(form, FormSpec) else form)
    try:
        yield
    finally:
        _SCOPE.reset(token)


@contextmanager
def strict_scope() -> Iterator[None]:
    """While this block runs, reading "the form in scope" with no scope entered is an error, in every thread (tests:
    proves that no request path silently falls back to the default form)."""
    before, _STRICT[0] = _STRICT[0], True
    try:
        yield
    finally:
        _STRICT[0] = before


def default_dir() -> Path:
    """The default form's folder: the latest published CBAC (registry), else the built-in one."""
    if _DEFAULT[0] is not None:
        return _DEFAULT[0]
    uploaded = store_dir() / "active"  # layout before the form library (still read when no registry is set up)
    return uploaded if (uploaded / "form.json").exists() else BUNDLED_DIR


def active_dir() -> Path:
    d = _SCOPE.get()
    if d is not None:
        return d
    if _STRICT[0]:
        raise RuntimeError("no form given: pass the record's FormSpec (or enter form_scope) instead of the default")
    return default_dir()


def form_key() -> str:
    """Cache key of the form in scope: its folder (a published version's files never change)."""
    return str(active_dir())


def get_form(path: Path | str) -> FormSpec:
    """The form version stored in a folder (cached: one shared, read-only object per folder)."""
    return _load_form(str(path))


def default_form() -> FormSpec:
    return get_form(default_dir())


def current_form(form: FormSpec | None = None) -> FormSpec:
    """`form` when given, else the form in scope (see form_scope), else the default form."""
    return form if form is not None else _load_form(form_key())


def template_path(form: FormSpec | None = None) -> Path:
    return current_form(form).dir / "template.pdf"


def load_layout(form: FormSpec | None = None) -> dict[str, Any]:
    """Fill coordinates, with optional hand calibration from overrides.json merged per field
    ({"field_id": {"rect": [...]}} replaces keys; {"_shift": {"field_id": [dx, dy]}} nudges everything of a field)."""
    form = current_form(form)
    d = form.dir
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

    return expand_layout(layout, form)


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


def load_form() -> FormSpec:
    """The questionnaire in scope (see form_scope), with repeating groups expanded into one block per member."""
    return _load_form(form_key())


load_form.cache_clear = reload_form  # type: ignore[attr-defined]  # older callers / tests


@lru_cache(maxsize=32)
def _load_form(key: str) -> FormSpec:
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
    form = FormSpec()
    dict.update(form, freeze(raw))
    form.dir = Path(key)
    return form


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
    if "actions" not in sc:  # generated before referral rules were written into form.json: take them from its lexicon
        legacy = _lexicon_scoring(raw.get("form_id"))
        if "high_risk_above" in legacy:
            sc.setdefault("high_risk_above", legacy["high_risk_above"])
        if legacy.get("actions"):
            sc["actions"] = list(legacy["actions"])
    sc.setdefault("enabled", scored or bool(sc.get("actions")))


def _lexicon_scoring(form_id: str | None) -> dict[str, Any]:
    """The scoring rules of the lexicon written for this form (lexicon/<form_id>_lexicon.json), if there is one."""
    if not form_id or not re.fullmatch(r"[a-z0-9_]+", form_id):
        return {}
    path = FORMS_DIR / "lexicon" / f"{form_id}_lexicon.json"
    if not path.exists():
        return {}
    lex = json.loads(path.read_text(encoding="utf-8"))
    return lex.get("scoring", {}) if lex.get("form_id") == form_id else {}


def field(field_id: str, form: FormSpec | None = None) -> dict[str, Any]:
    return current_form(form)["by_id"][field_id]


def fields(form: FormSpec | None = None) -> list[dict[str, Any]]:
    return current_form(form)["fields"]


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
    f = (by_id if by_id is not None else current_form()["by_id"]).get(cond["field"], {})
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


def apply_rules(answers: dict[str, Any], meta: dict[str, Any] | None = None, form: FormSpec | None = None) -> list[str]:
    """After any change: recompute derived fields and drop answers whose condition is now false (e.g. a women-only
    section once sex is recorded as male), with their metadata. Only drops when every field the condition reads is
    answered. Returns the dropped field ids."""
    form = current_form(form)
    dropped = []
    for f in form["fields"]:
        cond = f.get("applies_if")
        here = f["id"] in answers or (meta is not None and f["id"] in meta)  # a stale review marker goes too
        if cond and here and all(not _empty(answers.get(c)) for c in condition_fields(cond)) \
                and not condition_met(cond, answers):
            answers.pop(f["id"], None)
            if meta is not None:
                meta.pop(f["id"], None)
            dropped.append(f["id"])
    for f in form["fields"]:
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


# The interviewer's own details a form can fill from their profile ("prefill": "user.<key>"). Badge number and
# district are set by a supervisor only; the interviewer edits the rest (Settings > My details).
PROFILE_KEYS = ("name", "badge_no", "district", "block", "phc", "sub_centre", "village", "mpw_anm_name")
SUPERVISOR_KEYS = frozenset({"badge_no", "district"})
PREFILL_SOURCES = frozenset({"today", *(f"user.{k}" for k in PROFILE_KEYS)})


def worker_field(f: dict[str, Any]) -> bool:
    """Answered by the interviewer (name, badge, district, date...), never by the family."""
    return f.get("answered_by") == "worker" or bool(f.get("prefill"))


def spoken(f: dict[str, Any]) -> bool:
    """Asked aloud and matched against what the family says: neither computed nor the interviewer's own detail."""
    return askable(f) and not worker_field(f)


def worker_fields(form: FormSpec | None = None) -> list[dict[str, Any]]:
    return [f for f in current_form(form)["fields"] if askable(f) and worker_field(f)]


def applicable_fields(answers: dict[str, Any], form: FormSpec | None = None) -> list[dict[str, Any]]:
    """Questions that count for progress: asked (non-derived) and applicable (their applies_if holds)."""
    return [f for f in current_form(form)["fields"] if askable(f) and applies(f, answers)]


def prefill_values(user: dict[str, Any] | None, form: FormSpec | None = None) -> dict[str, Any]:
    user = user or {}
    out: dict[str, Any] = {}
    for f in current_form(form)["fields"]:
        src = f.get("prefill")
        if src == "today":
            out[f["id"]] = date.today().isoformat()
        elif src and src.startswith("user."):
            val = user.get(src.split(".", 1)[1])
            if val:
                out[f["id"]] = val
    return out


def display_name(answers: dict[str, Any], form: FormSpec | None = None) -> str | None:
    """The respondent's name for lists: the first person-name question the interviewer does not answer themselves."""
    f = next((f for f in current_form(form)["fields"] if f.get("kind") == "person_name" and not worker_field(f)
              and answers.get(f["id"])), None)
    return answers[f["id"]] if f else None


def public_form(form: FormSpec | None = None) -> dict[str, Any]:
    """Form JSON for the frontend (no internal lookup table)."""
    return {k: v for k, v in current_form(form).items() if k != "by_id"}
