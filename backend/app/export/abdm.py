"""ABDM health information documents (NRCeS FHIR IG for ABDM, package ndhm.in 6.5.0): a WellnessRecord with one
coded Observation per mapped health question, and a HealthDocumentRecord carrying the filled form PDF.

Structure follows the IG's published examples: a `document` Bundle (DocumentBundle profile, confidentiality "V"),
Composition first, every entry addressed as urn:uuid, Patient / Practitioner / Organization with the IG's profiles,
ABHA as the Patient identifier (https://healthid.ndhm.gov.in), the facility's HFR id (https://facility.ndhm.gov.in).
Nothing here talks to the ABDM network: these are the documents an ABDM-integrated system (HIP) would share.
"""
from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
from typing import Any

from .fhir import patient, uid
from .standards import SECTIONS, UCUM, base_url

NRCES = "https://nrces.in/ndhm/fhir/r4/StructureDefinition/"
IST = timezone(timedelta(hours=5, minutes=30))
V2_0203 = "http://terminology.hl7.org/CodeSystem/v2-0203"
_CATEGORY = {"body": "exam", "physical": "activity", "lifestyle": "social-history", "general": "survey", "women": "exam"}


def ist(iso: str | None) -> str:
    d = datetime.fromisoformat(iso) if iso else datetime.now(timezone.utc)
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone(IST).isoformat(timespec="seconds")


def _ref(rid: str, display: str | None = None) -> dict[str, str]:
    r = {"reference": f"urn:uuid:{rid}"}
    if display:
        r["display"] = display
    return r


def _people(doc: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    rid = doc["record"]["id"]
    pat = patient(doc, uid("patient", rid), NRCES + "Patient")
    who = doc["collector"].get("name") or "Field worker"
    prac = {"resourceType": "Practitioner", "id": uid("practitioner", rid), "meta": {"profile": [NRCES + "Practitioner"]},
            "identifier": [{"type": {"coding": [{"system": V2_0203, "code": "PRN", "display": "Provider number"}]},
                            "system": f"{base_url()}/staff", "value": str(doc["collector"].get("id") or who)}],
            "name": [{"text": who}]}
    fac = doc["facility"]
    org: dict[str, Any] = {"resourceType": "Organization", "id": uid("organization", rid),
                           "meta": {"profile": [NRCES + "Organization"]}, "name": fac.get("name") or "Health facility"}
    if fac.get("hfr_id"):
        org["identifier"] = [{"type": {"coding": [{"system": V2_0203, "code": "PRN", "display": "Provider number"}]},
                              "system": "https://facility.ndhm.gov.in", "value": fac["hfr_id"]}]
    return pat, prac, org


def _bundle(doc: dict[str, Any], kind: str, composition: dict[str, Any], resources: list[dict[str, Any]]) -> dict[str, Any]:
    ts = ist(doc["record"]["submitted_at"])
    return {"resourceType": "Bundle", "id": uid(kind, doc["record"]["id"]),
            "meta": {"versionId": "1", "lastUpdated": ts, "profile": [NRCES + "DocumentBundle"],
                     "security": [{"system": "http://terminology.hl7.org/CodeSystem/v3-Confidentiality", "code": "V",
                                   "display": "very restricted"}]},
            "identifier": {"system": f"{base_url()}/bundle", "value": uid(kind, "bundle", doc["record"]["id"])},
            "type": "document", "timestamp": ts,
            "entry": [{"fullUrl": f"urn:uuid:{r['id']}", "resource": r} for r in [composition, *resources]]}


def _composition(doc: dict[str, Any], kind: str, type_: dict[str, Any], title: str, pat: dict, prac: dict, org: dict,
                 sections: list[dict[str, Any]]) -> dict[str, Any]:
    return {"resourceType": "Composition", "id": uid(kind, "composition", doc["record"]["id"]),
            "meta": {"profile": [NRCES + kind]}, "language": "en-IN",
            "identifier": {"system": f"{base_url()}/composition", "value": uid(kind, "composition", doc["record"]["id"])},
            "status": "final", "type": type_, "subject": _ref(pat["id"], (pat.get("name") or [{}])[0].get("text")),
            "date": ist(doc["record"]["submitted_at"]), "author": [_ref(prac["id"], prac["name"][0]["text"])],
            "title": title, "custodian": _ref(org["id"], org["name"]), "section": sections}


def _value(a: dict[str, Any]) -> dict[str, Any]:
    v, t = a["value"], a["type"]
    if t in ("int", "number", "derived") and a.get("unit"):
        return {"valueQuantity": {"value": v, "unit": a["unit"], "system": UCUM, "code": a["unit"]}}
    if t in ("int", "derived", "auto"):
        return {"valueInteger": int(v)}
    if t == "number":
        return {"valueQuantity": {"value": v}}
    if t in ("choice", "yesno"):
        cc: dict[str, Any] = {"text": (a.get("value_label") or {}).get("en", str(v))}
        if a.get("value_code"):
            cc["coding"] = [a["value_code"]]
        return {"valueCodeableConcept": cc}
    if t == "multi":
        return {"valueString": ", ".join((lab or {}).get("en", str(x)) for x, lab in zip(v, a.get("value_label") or []))}
    return {"valueString": str(v)}


def wellness_record(doc: dict[str, Any]) -> dict[str, Any] | None:
    """The WellnessRecord of a health form's record; None when no answer is mapped to a health observation."""
    pat, prac, org = _people(doc)
    when = ist(doc["record"]["submitted_at"])
    obs_by_section: dict[str, list[dict[str, Any]]] = {}

    def add(section: str, code: dict[str, Any], text: str, value: dict[str, Any], key: str) -> None:
        o = {"resourceType": "Observation", "id": uid("obs", doc["record"]["id"], key),
             "meta": {"profile": [NRCES + SECTIONS[section][1]]}, "status": "final",
             "category": [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/observation-category",
                                       "code": _CATEGORY[section]}]}],
             "code": {"coding": [code], "text": text}, "subject": _ref(pat["id"]), "effectiveDateTime": when,
             "performer": [_ref(prac["id"])], **value}
        obs_by_section.setdefault(section, []).append(o)

    for a in doc["answers"]:
        if a.get("role") == "observation" and a.get("observation_section") in SECTIONS:
            add(a["observation_section"], a["code"], a["label"].get("en", ""), _value(a), a["field_id"])
    if not obs_by_section:
        return None
    if doc["subject"].get("age") is not None:
        add("general", doc["age_code"], "Age", {"valueQuantity": {"value": doc["subject"]["age"], "unit": "a",
                                                                 "system": UCUM, "code": "a"}}, "age")
    if doc.get("score"):
        add("general", {"system": f"{base_url()}/CodeSystem/{doc['form']['form_id']}", "code": "score_total",
                        "display": "Total risk score"}, "Total risk score", {"valueInteger": int(doc["score"]["total"])}, "score")
    sections = [{"title": SECTIONS[s][0], "entry": [_ref(o["id"], SECTIONS[s][1]) for o in obs]}
                for s, obs in obs_by_section.items()]
    comp = _composition(doc, "WellnessRecord", {"text": "Wellness Record"}, "Wellness Record", pat, prac, org, sections)
    return _bundle(doc, "WellnessRecord", comp, [pat, prac, org, *[o for obs in obs_by_section.values() for o in obs]])


def health_document_record(doc: dict[str, Any], pdf: bytes) -> dict[str, Any]:
    """The filled form (identifiers masked) as a HealthDocumentRecord."""
    pat, prac, org = _people(doc)
    title = doc["form"]["title"].get("en") or doc["form"]["form_id"]
    ref = {"resourceType": "DocumentReference", "id": uid("docref", doc["record"]["id"]),
           "meta": {"profile": [NRCES + "DocumentReference"]}, "status": "current", "docStatus": "final",
           "type": {"text": title}, "subject": _ref(pat["id"]), "date": ist(doc["record"]["submitted_at"]),
           "author": [_ref(prac["id"])], "custodian": _ref(org["id"]),
           "content": [{"attachment": {"contentType": "application/pdf", "language": "en-IN",
                                       "data": base64.b64encode(pdf).decode("ascii"), "title": title,
                                       "creation": ist(doc["record"]["submitted_at"])}}]}
    comp = _composition(doc, "HealthDocumentRecord",
                        {"coding": [{"system": "http://snomed.info/sct", "code": "419891008", "display": "Record artifact"}],
                         "text": "Record artifact"}, "Health Document", pat, prac, org,
                        [{"title": "Health Document", "entry": [_ref(ref["id"], "DocumentReference")]}])
    return _bundle(doc, "HealthDocumentRecord", comp, [pat, prac, org, ref])
