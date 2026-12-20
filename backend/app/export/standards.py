"""Per-form mapping of questions to standards, used by every export format.

Stored in form.json as `standards`:
  {"health": true,                       # a health form: ABDM WellnessRecord export applies
   "fields": {"<field id>": {"role": "<role>",              # what the answer *is* (patient name, village LGD code...)
                             "section": "<wellness section>", # observations only: where in the WellnessRecord
                             "code": {"system", "code", "display"},       # LOINC / SNOMED CT; else a local code
                             "values": {"<option value>": {"system", "code", "display"}}}}}  # coded answers
A household block's template id maps every member's copy (p1_q2_name -> q2_name).

Codes are only attached where the meaning is certain; everything else is exported with a JanVaani local code
(LOCAL_SYSTEM) and its label, which is honest and still machine-readable. Codes should be reviewed by a terminology
expert before production use.
"""
from __future__ import annotations

import copy
import os
import re
from typing import Any

LOINC = "http://loinc.org"  # NOSONAR - canonical FHIR code-system URI (an identifier, never fetched); must stay http
SNOMED = "http://snomed.info/sct"
UCUM = "http://unitsofmeasure.org"
SYSTEMS = {"loinc": LOINC, "snomed": SNOMED}


def base_url() -> str:
    return os.environ.get("EXPORT_SYSTEM_BASE", "https://janvaani.in/fhir").rstrip("/")


def local_system(form_id: str) -> str:
    return f"{base_url()}/CodeSystem/{form_id}"


# What an answer can stand for in exports. Patient / place / facility roles feed the FHIR Patient, Organization and
# Practitioner; "observation" becomes a coded Observation (ABDM) / a coded answer (JSON, CSV codebook).
ROLES = {
    "patient_name": "Name of the person", "patient_age": "Age (years)", "patient_sex": "Sex",
    "patient_phone": "Phone number", "patient_address": "Address", "patient_identifier": "Aadhaar / other ID (masked)",
    "abha_number": "ABHA number", "abha_address": "ABHA address", "village": "Village name",
    "lgd_village": "Village LGD code", "facility_name": "Health facility name", "hfr_facility": "Facility HFR id",
    "performer_name": "Name of the health worker", "encounter_date": "Date of the visit", "observation": "Health observation",
}
SECTIONS = {  # NRCeS WellnessRecord section titles and the Observation profile each holds
    "body": ("Body Measurement", "ObservationBodyMeasurement"),
    "physical": ("Physical Activity", "ObservationPhysicalActivity"),
    "general": ("General Assessment", "ObservationGeneralAssessment"),
    "women": ("Women Health", "ObservationWomenHealth"),
    "lifestyle": ("Lifestyle", "ObservationLifestyle"),
}
YES = {"system": SNOMED, "code": "373066001", "display": "Yes"}
NO = {"system": SNOMED, "code": "373067005", "display": "No"}


def _c(system: str, code: str, display: str) -> dict[str, str]:
    return {"system": system, "code": code, "display": display}


def _obs(section: str, code: dict[str, str] | None = None, values: dict[str, Any] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"role": "observation", "section": section}
    if code:
        out["code"] = code
    if values:
        out["values"] = values
    return out


_YN = {"Y": YES, "N": NO}
# The CBAC (NP-NCD Community Based Assessment Checklist), shipped with the app.
CBAC: dict[str, Any] = {"health": True, "fields": {
    "name": {"role": "patient_name"}, "age": {"role": "patient_age"}, "sex": {"role": "patient_sex"},
    "telephone": {"role": "patient_phone"}, "address": {"role": "patient_address"},
    "identifier": {"role": "patient_identifier"}, "village": {"role": "village"},
    "sub_centre": {"role": "facility_name"}, "asha_name": {"role": "performer_name"}, "date": {"role": "encounter_date"},
    "a2_tobacco": _obs("lifestyle", _c(SNOMED, "365981007", "Finding of tobacco smoking behavior"),
                       {"never": _c(SNOMED, "266919005", "Never smoked tobacco")}),
    "a3_alcohol": _obs("lifestyle", _c(LOINC, "11331-6", "History of Alcohol use"), _YN),
    "a4_waist": _obs("body", _c(LOINC, "8280-0", "Waist Circumference at umbilicus by Tape measure")),
    "a5_activity": _obs("physical"),
    "a6_family_history": _obs("general", None, _YN),
    "health_insurance_scheme": {"role": "none"},
    "b1_breathless": _obs("general", _c(SNOMED, "267036007", "Dyspnea"), _YN),
    "b1_cough_2wk": _obs("general", _c(SNOMED, "49727002", "Cough"), _YN),
    "b1_blood_sputum": _obs("general", _c(SNOMED, "66857006", "Hemoptysis"), _YN),
    "b1_fever_2wk": _obs("general", _c(SNOMED, "386661006", "Fever"), _YN),
    "b1_weight_loss": _obs("general", _c(SNOMED, "89362005", "Weight loss"), _YN),
    "b1_night_sweats": _obs("general", _c(SNOMED, "42984000", "Night sweats"), _YN),
    "b1_fits": _obs("general", _c(SNOMED, "91175000", "Seizure"), _YN),
    "b2_breast_lump": _obs("women", _c(SNOMED, "89164003", "Breast lump"), _YN),
}}
for _fid in ("b1_anti_tb_drugs", "b1_family_tb", "b1_tb_history", "b1_mouth_opening", "b1_mouth_ulcer",
             "b1_voice_change", "b1_skin_patch", "b1_grip_difficulty", "b1_sensation_loss"):
    CBAC["fields"][_fid] = _obs("general", None, _YN)
for _fid in ("b2_nipple_discharge", "b2_breast_shape", "b2_bleeding_between", "b2_bleeding_menopause",
             "b2_bleeding_intercourse", "b2_foul_discharge"):
    CBAC["fields"][_fid] = _obs("women", None, _YN)
for _fid in ("c_cooking_fuel", "c_occupational"):
    CBAC["fields"][_fid] = _obs("general")
BUILTIN = {"cbac": CBAC}
AGE = _c(LOINC, "30525-0", "Age")
TYPE_ROLES = {"abha_number": "abha_number", "abha_address": "abha_address", "lgd_code": "lgd_village",
              "hfr_id": "hfr_facility", "identifier": "patient_identifier"}


def template_id(field_id: str) -> str:
    from ..forms.groups import split_instance

    s = split_instance(field_id)
    return s[1] if s else field_id


def standards_of(form: dict[str, Any]) -> dict[str, Any]:
    """The form's mapping: its own (set by a supervisor) over the built-in one for its form id, over roles implied by
    answer types (an ABHA number question is the ABHA number). Only questions the form has are kept."""
    ids = {template_id(f["id"]) for f in form.get("fields", [])}
    by_id = {template_id(f["id"]): f for f in form.get("fields", [])}
    builtin = copy.deepcopy(BUILTIN.get(form.get("form_id") or "", {}))
    own = form.get("standards") or {}
    out: dict[str, Any] = {"health": bool(own.get("health", builtin.get("health", False))), "fields": {}}
    for fid in ids:
        implied = {"role": TYPE_ROLES[by_id[fid]["type"]]} if by_id[fid]["type"] in TYPE_ROLES else None
        m = (own.get("fields") or {}).get(fid) or builtin.get("fields", {}).get(fid) or implied
        if m and m.get("role") not in (None, "none"):
            out["fields"][fid] = m
    return out


def mapping_for(std: dict[str, Any], field_id: str) -> dict[str, Any] | None:
    return std["fields"].get(template_id(field_id))


# ------------------------------------------------------------------ supervisor edits ("Map to standards")
class MappingError(ValueError):
    pass


def _verhoeff(digits: str) -> bool:
    from ..validation import verhoeff_ok

    return verhoeff_ok(digits)


def check_code(c: Any, what: str) -> dict[str, str]:
    if not isinstance(c, dict):
        raise MappingError(f"{what}: a code needs system, code and display.")
    system = SYSTEMS.get(str(c.get("system", "")).lower(), c.get("system"))
    code, display = str(c.get("code", "")).strip(), str(c.get("display", "")).strip()[:200]
    if system == LOINC and not re.fullmatch(r"\d{1,7}-\d", code):
        raise MappingError(f"{what}: a LOINC code looks like 8280-0.")
    if system == SNOMED and not (re.fullmatch(r"\d{6,18}", code) and _verhoeff(code)):
        raise MappingError(f"{what}: not a valid SNOMED CT concept id (its check digit does not match).")
    if system not in (LOINC, SNOMED):
        raise MappingError(f"{what}: use LOINC or SNOMED CT.")
    if not display:
        raise MappingError(f"{what}: add the code's display name.")
    return {"system": system, "code": code, "display": display}


def check_mapping(form: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    """Validate a supervisor's mapping for this form; returns the form's new `standards`."""
    ids = {template_id(f["id"]): f for f in form.get("fields", [])}
    cur = copy.deepcopy(form.get("standards") or {"fields": {}})
    if "health" in patch:
        cur["health"] = bool(patch["health"])
    for fid, m in (patch.get("fields") or {}).items():
        if fid not in ids:
            raise MappingError(f"Unknown question: {fid}")
        if m is None:
            cur["fields"].pop(fid, None)
            continue
        role = m.get("role")
        if role not in ROLES and role != "none":
            raise MappingError(f"Unknown role: {role}")
        out: dict[str, Any] = {"role": role}
        if role == "observation":
            if m.get("section") not in SECTIONS:
                raise MappingError("Choose where the observation goes: " + ", ".join(SECTIONS))
            out["section"] = m["section"]
            if m.get("code"):
                out["code"] = check_code(m["code"], ids[fid]["label"]["en"])
            values = {}
            opts = {o["value"] for o in ids[fid].get("options", [])}
            for v, c in (m.get("values") or {}).items():
                if v not in opts:
                    raise MappingError(f"Unknown option {v}")
                values[v] = check_code(c, f"{ids[fid]['label']['en']} = {v}")
            if values:
                out["values"] = values
        cur["fields"][fid] = out
    return cur
