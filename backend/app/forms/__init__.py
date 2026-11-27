"""Form definition loader.

The questionnaire is generated from the official PDF (see app/pdfform): `active/form.json` (questions),
`active/layout.json` (where each answer goes on that PDF) and `active/template.pdf` (the PDF itself).
A PDF uploaded at runtime lives in FORM_STORE/active and takes precedence over the bundled one.
"""
from __future__ import annotations

import copy
import json
import os
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

FORMS_DIR = Path(__file__).resolve().parent
BUNDLED_DIR = FORMS_DIR / "active"
I18N_DIR = FORMS_DIR.parent / "i18n"
LANGS = ("mr", "hi", "en")


def store_dir() -> Path:
    return Path(os.environ.get("FORM_STORE") or FORMS_DIR.parents[1] / "data" / "forms")


def active_dir() -> Path:
    uploaded = store_dir() / "active"
    return uploaded if (uploaded / "form.json").exists() else BUNDLED_DIR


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
    return layout


def _shifted(obj: Any, dx: float, dy: float) -> Any:
    if isinstance(obj, list) and len(obj) == 4 and all(isinstance(v, (int, float)) for v in obj):
        return [obj[0] + dx, obj[1] + dy, obj[2] + dx, obj[3] + dy]
    if isinstance(obj, list):
        return [_shifted(v, dx, dy) for v in obj]
    if isinstance(obj, dict):
        return {k: (v if k in ("page", "key", "score", "kind", "codes") else _shifted(v, dx, dy)) for k, v in obj.items()}
    return obj


def reload_form() -> None:
    """A new official PDF was ingested: drop every cache derived from the old questionnaire."""
    from .. import dialogue, langdetect, validation

    load_form.cache_clear()
    validation.record_model.cache_clear()
    validation._adapter.cache_clear()
    dialogue.topic_index.cache_clear()
    langdetect.lexicon.cache_clear()
    from .. import ttscache

    ttscache.allowed_texts.cache_clear()  # the fixed sentences that may be cached follow the new questions


@lru_cache(maxsize=1)
def load_form() -> dict[str, Any]:
    path = active_dir() / "form.json"
    if not path.exists():
        raise RuntimeError("No form generated yet: run `python -m app.pdfform ingest` (reads the official PDF).")
    raw = json.loads(path.read_text(encoding="utf-8"))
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
    raw.setdefault("scoring", {"high_risk_above": 4})
    return raw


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


def applies(f: dict[str, Any], answers: dict[str, Any]) -> bool:
    cond = f.get("applies_if")
    if not cond:
        return True
    return answers.get(cond["field"]) == cond["equals"]


def askable(f: dict[str, Any]) -> bool:
    return f["type"] != "derived"


def applicable_fields(answers: dict[str, Any]) -> list[dict[str, Any]]:
    """Questions that count for progress: asked (non-derived) and applicable (B2 only for females)."""
    return [f for f in fields() if askable(f) and applies(f, answers)]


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


def public_form() -> dict[str, Any]:
    """Form JSON for the frontend (no internal lookup table)."""
    form = load_form()
    return {k: v for k, v in form.items() if k != "by_id"}
