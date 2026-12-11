"""Scoring and referral actions, computed by code from the form definition (never by an LLM).

Everything comes from the form (form.json, built from the official PDF and the lexicon):
  field "scored"            the field adds a score: option scores, fixed "bands", or "bands_by" another answer,
                            or a derived field's bands (e.g. CBAC A1 age score from the Age answer)
  field "symptom" / "flags" yes/no symptom questions and the footnote flags they carry (e.g. CBAC TB */**)
  scoring.high_risk_above   threshold for the total ("a score above N indicates ...")
  scoring.actions           [{"id", "when": {...}, "text": {lang: ...}}] with when = {"total_above": N | "threshold"},
                            {"any_yes": {"symptom": true} | {"sections": [...]}}, {"flag": "tb_star"}
A form with no scored fields and no actions has scoring.enabled = false: no score card at all.
JanVaani does not diagnose: these are the checklist's own action rules, shown to the field worker.
"""
from __future__ import annotations

from typing import Any

from .forms import FormSpec, applies, band_for, bands_of, current_form, derived_value

YES = ("Y", True, "yes")


def threshold(form: FormSpec | None = None) -> int | None:
    """'A score above N indicates ... at risk': N is read from the official PDF (form.scoring.high_risk_above)."""
    v = current_form(form).get("scoring", {}).get("high_risk_above")
    return int(v) if v is not None else None


def field_score(f: dict[str, Any], answers: dict[str, Any]) -> int | None:
    if f["type"] == "derived":
        return derived_value(f, answers)
    if f.get("bands_by") or f.get("bands"):
        band = band_for(bands_of(f, answers), answers.get(f["id"]))
        return band["score"] if band else None
    val = answers.get(f["id"])
    return next((o["score"] for o in f.get("options", []) if o["value"] == val and "score" in o), None)


def item_scores(answers: dict[str, Any], form: FormSpec | None = None) -> dict[str, int | None]:
    """One score per scored question on the form, in form order."""
    return {f["id"]: field_score(f, answers) for f in current_form(form)["fields"] if f.get("scored")}


def _yes_fields(form: FormSpec, answers: dict[str, Any], sel: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for f in form["fields"]:
        picked = (sel.get("symptom") and f.get("symptom")) or f["section"] in sel.get("sections", [])
        if picked and applies(f, answers) and answers.get(f["id"]) in YES:
            out.append(f)
    return out


def _fired(form: FormSpec, when: dict[str, Any], total: int, limit: int | None, answers: dict[str, Any],
           flags: set[str]) -> bool:
    if "total_above" in when:
        n = limit if when["total_above"] == "threshold" else when["total_above"]
        return n is not None and total > int(n)
    if "any_yes" in when:
        return bool(_yes_fields(form, answers, when["any_yes"]))
    if "flag" in when:
        return when["flag"] in flags
    return False


def compute(answers: dict[str, Any], form: FormSpec | None = None) -> dict[str, Any]:
    form = current_form(form)
    sc = form.get("scoring", {})
    scores = item_scores(answers, form)
    total = sum(v for v in scores.values() if v is not None)
    limit = threshold(form)
    yes = _yes_fields(form, answers, {"symptom": True})
    flags = {fl for f in yes for fl in f.get("flags", [])}
    actions = [a for a in sc.get("actions", []) if _fired(form, a.get("when", {}), total, limit, answers, flags)]
    return {
        "enabled": bool(sc.get("enabled", bool(scores))),
        "items": scores,
        "total": total,
        "threshold": limit,
        "complete": all(v is not None for v in scores.values()),
        "high_risk": limit is not None and total > limit,
        "symptom_yes": [f["id"] for f in yes],
        "actions": [a["id"] for a in actions],
        "action_texts": {a["id"]: {lang: t.replace("{threshold}", str(limit)) for lang, t in a.get("text", {}).items()}
                         for a in actions},
    }
