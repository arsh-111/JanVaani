"""CBAC scoring and referral rules. Always computed by code, never by the LLM.

JanVaani does not diagnose: these are the checklist's own action rules, shown to the ASHA worker.
"""
from __future__ import annotations

from typing import Any

from .forms import applies, fields, load_form


def threshold() -> int:
    """'A score above N indicates ... at risk': N is read from the official PDF (form.scoring.high_risk_above)."""
    return int(load_form().get("scoring", {}).get("high_risk_above", 4))


def band_score(f: dict[str, Any], value: Any, sex: str | None) -> int | None:
    if not isinstance(value, (int, float)) or sex is None:
        return None
    for band in f["bands_by_sex"].get(sex, []):
        if value <= band["max"]:
            return band["score"]
    return None


def waist_score(waist: Any, sex: str | None) -> int | None:
    return band_score(load_form()["by_id"]["a4_waist"], waist, sex)


def item_scores(answers: dict[str, Any]) -> dict[str, int | None]:
    """One score per scored question on the form, in form order (all of Part A on the CBAC)."""
    out: dict[str, int | None] = {}
    for f in fields():
        if not f.get("scored"):
            continue
        if f["type"] == "derived":
            val = answers.get(f.get("derived_from", ""))
            out[f["id"]] = next((b["score"] for b in f.get("bands", []) if isinstance(val, int)
                                 and b["min"] <= val <= b["max"]), None)
        elif f.get("bands_by_sex"):
            out[f["id"]] = band_score(f, answers.get(f["id"]), answers.get("sex"))
        else:
            val = answers.get(f["id"])
            out[f["id"]] = next((o["score"] for o in f.get("options", []) if o["value"] == val), None)
    return out


def compute(answers: dict[str, Any]) -> dict[str, Any]:
    scores = item_scores(answers)
    total = sum(v for v in scores.values() if v is not None)
    limit = threshold()  # total > N => "may be at risk, prioritise for weekly NCD day"
    yes_fields = [f for f in fields()  # Part B symptom grid (Yes/No cells on the PDF)
                  if (f.get("symptom") or f["section"] in ("B1", "B2")) and applies(f, answers)
                  and answers.get(f["id"]) == "Y"]
    flags = {fl for f in yes_fields for fl in f.get("flags", [])}
    actions = []
    if total > limit:
        actions.append("risk_high")
    if yes_fields:
        actions.append("refer_mo")
    if "tb_star" in flags:
        actions.append("tb_sputum")
    if "tb_dstar" in flags:
        actions.append("tb_tracing")
    return {
        "items": scores,
        "total": total,
        "complete": all(v is not None for v in scores.values()),
        "high_risk": total > limit,
        "symptom_yes": [f["id"] for f in yes_fields],
        "actions": actions,
    }
