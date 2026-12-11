"""Generic HL7 FHIR R4: the form as a Questionnaire, a record as a QuestionnaireResponse (any form, uploaded ones too).
Answers are taken from the canonical document, so they are masked the same way."""
from __future__ import annotations

import uuid
from typing import Any

from ..forms import fields, load_form
from .standards import base_url, local_system, standards_of, template_id

_ITEM_TYPE = {"text": "string", "int": "integer", "number": "decimal", "date": "date", "choice": "choice",
              "yesno": "choice", "multi": "choice", "derived": "integer", "auto": "integer"}  # the rest: string
_UUID_NS = uuid.UUID("6f1c1d1e-7a43-4b8e-9b1e-2f9c3c5a8d10")


def uid(*parts: Any) -> str:
    """A stable UUID for a resource (the same record exports the same ids every time)."""
    return str(uuid.uuid5(_UUID_NS, "/".join(str(p) for p in parts)))


def questionnaire(form_id: str, version: int) -> dict[str, Any]:
    form = load_form()
    system = local_system(form_id)
    std = standards_of({**form, "form_id": form_id})["fields"]
    groups: dict[str, dict[str, Any]] = {}
    for s in form.get("sections", []):
        groups[s["id"]] = {"linkId": f"section-{s['id']}", "text": s.get("title", {}).get("en", s["id"]), "type": "group", "item": []}
    for f in fields():
        it: dict[str, Any] = {"linkId": f["id"], "text": f["label"].get("en", f["id"]), "type": _ITEM_TYPE.get(f["type"], "string"),
                              "required": bool(f.get("required"))}
        code = (std.get(template_id(f["id"])) or {}).get("code")
        if code:
            it["code"] = [code]
        if f["type"] in ("derived", "auto"):
            it["readOnly"] = True
        if f["type"] == "multi":
            it["repeats"] = True
        if f.get("options") and f["type"] in ("choice", "yesno", "multi"):
            it["answerOption"] = [{"valueCoding": {"system": system, "code": o["value"], "display": o["label"].get("en", o["value"])}}
                                  for o in f["options"]]
        tr = [{"url": "http://hl7.org/fhir/StructureDefinition/translation",
               "extension": [{"url": "lang", "valueCode": lang}, {"url": "content", "valueString": f["label"][lang]}]}
              for lang in ("mr", "hi") if f["label"].get(lang) and f["label"][lang] != f["label"].get("en")]
        if tr:
            it["_text"] = {"extension": tr}
        groups.setdefault(f["section"], {"linkId": f"section-{f['section']}", "text": f["section"], "type": "group", "item": []})
        groups[f["section"]]["item"].append(it)
    return {"resourceType": "Questionnaire", "id": uid("questionnaire", form_id, version),
            "url": f"{base_url()}/Questionnaire/{form_id}", "version": str(version), "name": _name(form_id),
            "title": form.get("title", {}).get("en", form_id), "status": "active",
            "subjectType": ["Patient"], "item": [g for g in groups.values() if g["item"]]}


def _name(form_id: str) -> str:
    n = "".join(p.capitalize() for p in form_id.replace("-", "_").split("_") if p)
    return n if n[:1].isalpha() else "Form" + n


def _answer(a: dict[str, Any], system: str) -> list[dict[str, Any]]:
    v, t = a["value"], a["type"]
    if t in ("choice", "yesno", "multi"):
        vals = v if isinstance(v, list) else [v]
        labels = a.get("value_label") if isinstance(a.get("value_label"), list) else [a.get("value_label")]
        return [{"valueCoding": {"system": system, "code": str(x), "display": (lab or {}).get("en", str(x))}}
                for x, lab in zip(vals, labels)]
    kind = _ITEM_TYPE.get(t, "string")
    if kind == "integer":
        return [{"valueInteger": int(v)}]
    if kind == "decimal":
        return [{"valueDecimal": float(v)}]
    if kind == "date":
        return [{"valueDate": str(v)}]
    return [{"valueString": str(v)}]


def questionnaire_response(doc: dict[str, Any], patient_ref: str | None = None) -> dict[str, Any]:
    form = load_form()
    system = local_system(doc["form"]["form_id"])
    by_section: dict[str, list[dict[str, Any]]] = {}
    sec_of = {f["id"]: f["section"] for f in fields()}
    for a in doc["answers"]:
        by_section.setdefault(sec_of.get(a["field_id"], ""), []).append(
            {"linkId": a["field_id"], "text": a["label"].get("en", ""), "answer": _answer(a, system)})
    items = [{"linkId": f"section-{s['id']}", "item": by_section[s["id"]]} for s in form.get("sections", []) if s["id"] in by_section]
    qr: dict[str, Any] = {"resourceType": "QuestionnaireResponse", "id": uid("qr", doc["record"]["id"]),
                          "identifier": {"system": f"{base_url()}/record", "value": doc["record"]["id"]},
                          "questionnaire": doc["form"]["questionnaire"], "status": "completed",
                          "authored": doc["record"]["submitted_at"], "item": items}
    who = doc["collector"]
    if who.get("badge_no"):  # the interviewer as a Practitioner, identified by their badge number
        qr["contained"] = [{"resourceType": "Practitioner", "id": "collector",
                            "identifier": [{"system": f"{base_url()}/badge", "value": str(who["badge_no"])}],
                            **({"name": [{"text": who["name"]}]} if who.get("name") else {})}]
        qr["author"] = {"reference": "#collector", **({"display": who["name"]} if who.get("name") else {})}
    elif who.get("name"):
        qr["author"] = {"display": who["name"]}
    if patient_ref:
        qr["subject"] = {"reference": patient_ref}
    return qr


def patient(doc: dict[str, Any], rid: str, profile: str | None = None) -> dict[str, Any]:
    """A FHIR Patient from the subject roles. The masked Aadhaar is never put in it (it identifies no one);
    the ABHA number (and address) are the identifiers, as ABDM expects."""
    s = doc["subject"]
    p: dict[str, Any] = {"resourceType": "Patient", "id": rid}
    if profile:
        p["meta"] = {"profile": [profile]}
    ids = []
    if s.get("abha_number"):
        ids.append({"type": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/v2-0203", "code": "MR",
                                         "display": "Medical record number"}]},
                    "system": "https://healthid.ndhm.gov.in", "value": s["abha_number"]})
    if s.get("abha_address"):
        ids.append({"type": {"text": "ABHA address"}, "system": "https://healthid.ndhm.gov.in/address", "value": s["abha_address"]})
    ids.append({"system": f"{base_url()}/record", "value": doc["record"]["id"]})
    p["identifier"] = ids
    if s.get("name"):
        p["name"] = [{"text": s["name"]}]
    if s.get("phone"):
        p["telecom"] = [{"system": "phone", "value": s["phone"], "use": "mobile"}]
    sex = (s.get("sex") or "").strip().lower()
    p["gender"] = {"f": "female", "m": "male", "o": "other"}.get(sex[:1], "unknown") if sex else "unknown"
    addr = {k: v for k, v in (("text", s.get("address")), ("city", s.get("village"))) if v}
    if s.get("lgd_village"):
        addr.setdefault("extension", []).append({"url": f"{base_url()}/StructureDefinition/lgd-village-code",
                                                 "valueCode": str(s["lgd_village"])})
    if addr:
        addr["country"] = "IN"
        p["address"] = [addr]
    return p


def bundle(doc: dict[str, Any], q: dict[str, Any]) -> dict[str, Any]:
    """A collection: the Questionnaire, the Patient and the QuestionnaireResponse of one record."""
    pid = uid("patient", doc["record"]["id"])
    pat = patient(doc, pid)
    qr = questionnaire_response(doc, f"urn:uuid:{pid}")
    return {"resourceType": "Bundle", "id": uid("fhir-bundle", doc["record"]["id"]), "type": "collection",
            "timestamp": doc["record"]["submitted_at"],
            "entry": [{"fullUrl": f"urn:uuid:{q['id']}", "resource": q}, {"fullUrl": f"urn:uuid:{pid}", "resource": pat},
                      {"fullUrl": f"urn:uuid:{qr['id']}", "resource": qr}]}
