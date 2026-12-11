"""The canonical export of one record: a single JSON shape every other format (CSV, FHIR, ABDM) is built from.

What is never in an export: transcripts and anything else the interview heard (field_meta, extracted answers), and
any full Aadhaar number. Identifier answers are masked (XXXX 9012), and any 12-digit number inside free text is
masked too. ABHA numbers / addresses are kept: they are what government health systems link a record by.
"""
from __future__ import annotations

import os
import re
from datetime import date, datetime, timezone
from typing import Any

from ..forms import fields, load_form, worker_field
from .standards import AGE, base_url, local_system, mapping_for, standards_of, template_id

SCHEMA = "janvaani.record/1"
_AADHAAR_RUN = re.compile(r"(?<![\d-])(\d{4})[ -]?(\d{4})[ -]?(\d{4})(?![\d-])")
_KEEP = {"abha_number", "abha_address", "lgd_code", "hfr_id"}  # identifiers government systems need in full


class NotExportable(Exception):
    def __init__(self, reason: str, code: str) -> None:
        super().__init__(reason)
        self.code = code


def check_exportable(rec: Any) -> None:
    """Only submitted (confirmed by the worker) records whose family agreed to sharing are ever exported."""
    if rec.status != "submitted" or not rec.locked:
        raise NotExportable("Only submitted records are exported.", "not_submitted")
    c = rec.consent or {}
    if not (c.get("screening") and c.get("share")):
        raise NotExportable("The family has not agreed to share this record.", "no_consent")


def mask_id(v: Any) -> str:
    s = re.sub(r"[\s-]", "", str(v))
    return "XXXX " + s[-4:] if len(s) > 4 else "XXXX"


def scrub(text: str) -> str:
    """A 12-digit run (an Aadhaar number said or typed into free text) keeps only its last four digits."""
    return _AADHAAR_RUN.sub(lambda m: "XXXX " + m.group(3), text)


def safe_value(f: dict[str, Any], v: Any) -> Any:
    if f["type"] == "identifier" or f.get("sensitive"):
        return mask_id(v)
    if f["type"] in _KEEP:
        return v
    if isinstance(v, str):
        return scrub(v)
    if isinstance(v, list):
        return [scrub(x) if isinstance(x, str) else x for x in v]
    return v


def safe_answers(answers: dict[str, Any]) -> dict[str, Any]:
    """The record's answers with every identifier masked (for rendering the PDF that goes into an export)."""
    by_id = load_form()["by_id"]
    return {k: safe_value(by_id[k], v) if k in by_id else v for k, v in answers.items()}


def _label(f: dict[str, Any], v: Any) -> dict[str, str] | None:
    o = next((o for o in f.get("options", []) if o["value"] == v), None)
    return o["label"] if o else None


def _iso(d: datetime | None) -> str | None:
    if d is None:
        return None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).isoformat()


def _worker_answer(answers: dict[str, Any], source: str) -> Any:
    """What the interviewer gave on this record for one profile detail (badge number, district), if the form asks."""
    return next((answers.get(f["id"]) for f in fields() if f.get("prefill") == source and answers.get(f["id"])), None)


def record_doc(rec: Any, collector: Any | None = None) -> dict[str, Any]:
    """The canonical document of a submitted record (call inside the record's form scope)."""
    form = load_form()
    form_id = rec.form_id or form.get("form_id") or "cbac"
    std = standards_of({**form, "form_id": form_id})
    answers = rec.answers or {}
    items: list[dict[str, Any]] = []
    roles: dict[str, Any] = {}
    secs = {s["id"]: s.get("title", {}) for s in form.get("sections", [])}
    for f in fields():
        v = answers.get(f["id"])
        if v in (None, "", []):
            continue
        m = mapping_for(std, f["id"]) or {}
        value = safe_value(f, v)
        item: dict[str, Any] = {"field_id": f["id"], "template_id": template_id(f["id"]), "label": f["label"],
                                "section": secs.get(f["section"], {}).get("en", f["section"]), "type": f["type"],
                                "value": value.isoformat() if isinstance(value, date) else value}
        if f.get("unit"):
            item["unit"] = f["unit"]
        if worker_field(f):
            item["answered_by"] = "worker"  # the interviewer's own detail, not the family's answer
        if f["type"] in ("choice", "yesno"):
            item["value_label"] = _label(f, v)
        elif f["type"] == "multi":
            item["value_label"] = [_label(f, x) for x in v]
        if m.get("role"):
            item["role"] = m["role"]
            roles.setdefault(m["role"], (f, value))
        if m.get("code"):
            item["code"] = m["code"]
        elif m.get("role") == "observation":
            item["code"] = {"system": local_system(form_id), "code": template_id(f["id"]), "display": f["label"]["en"]}
        if m.get("values"):
            vals = v if isinstance(v, list) else [v]
            coded = [m["values"][x] for x in vals if x in m["values"]]
            if coded:
                item["value_code"] = coded if isinstance(v, list) else coded[0]
        if m.get("role") == "observation" and m.get("section"):
            item["observation_section"] = m["section"]
        items.append(item)

    def role(name: str) -> Any:
        return roles[name][1] if name in roles else None

    def option_label(name: str) -> str | None:
        if name not in roles:
            return None
        f, v = roles[name]
        return (_label(f, v) or {}).get("en") or str(v)

    profile = (getattr(collector, "profile", None) or {}) if collector is not None else {}
    hfr = role("hfr_facility") or profile.get("hfr_id") or os.environ.get("DEFAULT_HFR_ID") or None
    doc: dict[str, Any] = {
        "schema": SCHEMA,
        "record": {"id": rec.id, "status": rec.status, "language": rec.language, "created_at": _iso(rec.created_at),
                   "submitted_at": _iso(rec.submitted_at)},
        "form": {"form_id": form_id, "version": rec.form_version or 1, "build": form.get("version"),
                 "title": form.get("title", {}), "source_lang": form.get("source_lang", "en"),
                 "questionnaire": f"{base_url()}/Questionnaire/{form_id}|{rec.form_version or 1}",
                 "health": std["health"]},
        "consent": {k: (rec.consent or {}).get(k) for k in ("screening", "share", "notice_version", "language",
                                                             "recorded_at", "method")},
        "subject": {"name": role("patient_name"), "age": role("patient_age"), "sex": option_label("patient_sex"),
                    "phone": role("patient_phone"), "address": role("patient_address"),
                    "identifier": role("patient_identifier"),  # masked
                    "abha_number": role("abha_number"), "abha_address": role("abha_address"),
                    "village": role("village"), "lgd_village": role("lgd_village")},
        "facility": {"name": role("facility_name") or profile.get("sub_centre") or profile.get("phc"), "hfr_id": hfr},
        "collector": {"role": "field worker", "name": role("performer_name") or getattr(collector, "full_name", None),
                      "id": getattr(collector, "id", None),
                      "badge_no": _worker_answer(answers, "user.badge_no") or profile.get("badge_no"),
                      "district": _worker_answer(answers, "user.district") or profile.get("district")},
        "encounter_date": str(role("encounter_date") or (rec.submitted_at.date().isoformat() if rec.submitted_at else "")),
        "answers": items,
        "age_code": AGE,
    }
    if form.get("scoring", {}).get("enabled"):
        from ..scoring import compute

        s = compute(answers)
        doc["score"] = {"total": s["total"], "high_risk": s["high_risk"], "actions": s.get("actions", [])}
    return doc
