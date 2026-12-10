"""Government-ready export: consent gating, supervisor-only access, Aadhaar masking, no transcripts, audit trail,
the four formats (json, csv, FHIR R4, ABDM NRCeS documents), standards mapping and the new answer types."""
import base64
import io
import json
import os
import shutil
import subprocess
import zipfile
from datetime import datetime, timezone

import pytest

from app.db import AuditLog, Record, get_db

from .conftest import full_female_answers
from .test_integration import client, login  # noqa: F401  (fixture re-use)

AADHAAR = "234123412346"
CONSENT = {"screening": True, "share": True, "notice_version": "2026-12-v1", "language": "mr"}
SECRET = "my aadhaar is 2341 2341 2346 and I said a secret"


def _hdr(token):
    return {"Authorization": f"Bearer {token}"}


def _record(client, consent=CONSENT, submitted=True, **over):  # noqa: F811
    asha = login(client)
    body = {"lang": "mr"} if consent is None else {"lang": "mr", "consent": consent}
    r = client.post("/api/sessions", json=body, headers=_hdr(asha))
    assert r.status_code == 200, r.text
    rid = r.json()["record_id"]
    with get_db() as db:
        rec = db.get(Record, rid)
        rec.answers = full_female_answers(identifier=AADHAAR, address=f"House 12, Aadhaar {AADHAAR[:4]} {AADHAAR[4:8]} {AADHAAR[8:]}",
                                          **over)
        rec.field_meta = {k: {"status": "confirmed", "transcript": SECRET} for k in rec.answers}
        if submitted:
            rec.status, rec.locked, rec.submitted_at = "submitted", True, datetime.now(timezone.utc)
        db.commit()
    return asha, rid


def _export(client, rid, fmt, token=None):  # noqa: F811
    return client.get(f"/api/records/{rid}/export?format={fmt}", headers=_hdr(token or login(client, "supervisor", "super123")))


def _all_text(resp) -> str:
    if resp.headers["content-type"].startswith("application/zip"):
        z = zipfile.ZipFile(io.BytesIO(resp.content))
        return "\n".join(z.read(n).decode("utf-8-sig") for n in z.namelist())
    return resp.content.decode("utf-8")


# --- consent ------------------------------------------------------------------------------------------------------

def test_consent_is_recorded_and_refusal_does_not_start(client):  # noqa: F811
    asha = login(client)
    no = client.post("/api/sessions", json={"lang": "mr", "consent": {**CONSENT, "screening": False}}, headers=_hdr(asha))
    assert no.status_code == 422
    _, rid = _record(client, submitted=False)
    with get_db() as db:
        c = db.get(Record, rid).consent
        assert c["screening"] and c["share"] and c["notice_version"] == "2026-12-v1" and c["recorded_at"]
        assert "consent" in [a.action for a in db.query(AuditLog).filter_by(record_id=rid)]


@pytest.mark.parametrize("consent,submitted,code", [
    (None, True, "no_consent"),
    ({**CONSENT, "share": False}, True, "no_consent"),
    (CONSENT, False, "not_submitted"),
])
def test_export_is_blocked_without_consent_or_submit(client, consent, submitted, code):  # noqa: F811
    _, rid = _record(client, consent=consent, submitted=submitted)
    r = _export(client, rid, "json")
    assert r.status_code == 409 and r.json()["detail"]["code"] == code


def test_sharing_can_be_withdrawn_after_submit_but_not_granted(client):  # noqa: F811
    asha, rid = _record(client, consent={**CONSENT, "share": False})
    assert client.post(f"/api/records/{rid}/consent", headers=_hdr(asha), json=CONSENT).status_code == 409
    asha, rid = _record(client)
    r = client.post(f"/api/records/{rid}/consent", headers=_hdr(asha), json={**CONSENT, "share": False})
    assert r.status_code == 200
    assert _export(client, rid, "json").status_code == 409


# --- access and audit ---------------------------------------------------------------------------------------------

def test_only_supervisors_export_and_every_export_is_audited(client):  # noqa: F811
    asha, rid = _record(client)
    assert _export(client, rid, "json", token=asha).status_code == 403
    assert client.get("/api/exports?format=json", headers=_hdr(asha)).status_code == 403
    assert _export(client, rid, "json").status_code == 200
    sup = login(client, "supervisor", "super123")
    log = client.get("/api/exports/log", headers=_hdr(sup)).json()
    assert any(e["record_id"] == rid and e["detail"]["format"] == "json" for e in log)


def test_bulk_export_skips_and_counts_what_cannot_go(client):  # noqa: F811
    _, ok = _record(client)
    _record(client, consent=None)
    sup = login(client, "supervisor", "super123")
    r = client.get("/api/exports?format=json&form_id=cbac", headers=_hdr(sup))
    assert r.status_code == 200
    body = r.json()
    assert [d["record"]["id"] for d in body["documents"]] == [ok] and body["records"] == 1
    assert body["skipped"].get("no_consent") == 1
    with get_db() as db:
        last = db.query(AuditLog).filter_by(action="export").order_by(AuditLog.id.desc()).first()
        assert last.detail["records"] == 1


# --- privacy in every format --------------------------------------------------------------------------------------

@pytest.mark.parametrize("fmt", ["json", "csv", "fhir", "abdm"])
def test_no_full_aadhaar_and_no_transcripts_in_any_format(client, fmt):  # noqa: F811
    _, rid = _record(client)
    r = _export(client, rid, fmt)
    assert r.status_code == 200, r.text
    text = _all_text(r)
    assert AADHAAR not in text and "2341 2341 2346" not in text and "secret" not in text and '"transcript"' not in text
    assert "XXXX 2346" in text
    if fmt == "abdm":  # the filled PDF inside the HealthDocumentRecord is masked too
        import fitz

        docs = json.loads(text)["HealthDocumentRecord"]["entry"]
        att = next(e["resource"]["content"][0]["attachment"] for e in docs if e["resource"]["resourceType"] == "DocumentReference")
        pdf = fitz.open(stream=base64.b64decode(att["data"]), filetype="pdf")
        words = "".join(p.get_text() for p in pdf).replace(" ", "")
        assert AADHAAR not in words


# --- format structure ---------------------------------------------------------------------------------------------

def test_csv_has_a_codebook(client):  # noqa: F811
    _, rid = _record(client)
    z = zipfile.ZipFile(io.BytesIO(_export(client, rid, "csv").content))
    names = z.namelist()
    assert any(n.startswith("codebook_") for n in names) and any(n.endswith(".csv") and "codebook" not in n for n in names)


def test_fhir_bundle_has_questionnaire_and_response(client):  # noqa: F811
    _, rid = _record(client)
    b = _export(client, rid, "fhir").json()
    assert b["resourceType"] == "Bundle" and b["type"] == "collection"
    kinds = [e["resource"]["resourceType"] for e in b["entry"]]
    assert {"Questionnaire", "QuestionnaireResponse", "Patient"} <= set(kinds)
    qr = next(e["resource"] for e in b["entry"] if e["resource"]["resourceType"] == "QuestionnaireResponse")
    assert qr["status"] == "completed" and qr["questionnaire"].startswith("http")
    q = next(e["resource"] for e in b["entry"] if e["resource"]["resourceType"] == "Questionnaire")
    assert {i["linkId"] for i in _items(qr["item"])} <= {i["linkId"] for i in _items(q["item"])}
    tob = next(i for i in _items(q["item"]) if i["linkId"] == "a2_tobacco")
    assert (tob["code"][0]["system"], tob["code"][0]["code"]) == ("http://snomed.info/sct", "365981007")


def _items(items):
    for i in items:
        yield i
        yield from _items(i.get("item", []))


def test_abdm_documents_follow_the_nrces_shape(client):  # noqa: F811
    _, rid = _record(client)
    docs = _export(client, rid, "abdm").json()
    for kind in ("WellnessRecord", "HealthDocumentRecord"):
        b = docs[kind]
        assert b["resourceType"] == "Bundle" and b["type"] == "document"
        assert b["meta"]["profile"] == ["https://nrces.in/ndhm/fhir/r4/StructureDefinition/DocumentBundle"]
        assert all(e["fullUrl"].startswith("urn:uuid:") for e in b["entry"])
        comp = b["entry"][0]["resource"]
        assert comp["resourceType"] == "Composition"
        assert comp["meta"]["profile"] == [f"https://nrces.in/ndhm/fhir/r4/StructureDefinition/{kind}"]
        refs = {e["fullUrl"] for e in b["entry"]}
        for s in comp["section"]:
            assert all(x["reference"] in refs for x in s["entry"])
    wr = docs["WellnessRecord"]["entry"][0]["resource"]
    assert {s["title"] for s in wr["section"]} >= {"Lifestyle", "Body Measurement"}


def test_non_health_form_has_no_abdm_documents(client, monkeypatch):  # noqa: F811
    from app.export import standards

    monkeypatch.setitem(standards.BUILTIN, "cbac", {**standards.CBAC, "health": False})
    _, rid = _record(client)
    assert _export(client, rid, "abdm").status_code == 422


# --- standards and answer types -----------------------------------------------------------------------------------

def test_mapping_checks_codes():
    from app.export.standards import MappingError, check_code

    check_code({"system": "http://snomed.info/sct", "code": "365981007", "display": "Tobacco use"}, "q")
    check_code({"system": "http://loinc.org", "code": "8280-0", "display": "Waist"}, "q")
    for bad in ({"system": "http://snomed.info/sct", "code": "365981008"}, {"system": "http://loinc.org", "code": "8280"}):
        with pytest.raises(MappingError):
            check_code({**bad, "display": "x"}, "q")


def test_new_answer_types(monkeypatch):
    from app import extraction, validation

    assert validation._check_abha_number("12 3456 7890 1234") == "12-3456-7890-1234"
    with pytest.raises(ValueError):
        validation._check_abha_number("1234")
    import re

    assert re.fullmatch(validation.ABHA_ADDRESS, "kavita.p@abdm") and not re.fullmatch(validation.ABHA_ADDRESS, "k@gmail.com")
    assert re.fullmatch(validation.LGD_CODE, "563412") and not re.fullmatch(validation.LGD_CODE, "000")
    assert re.fullmatch(validation.HFR_ID, "IN2710000123") and not re.fullmatch(validation.HFR_ID, "2710000123")

    form = {"by_id": {t: {"id": t, "type": t} for t in ("abha_number", "abha_address", "lgd_code", "hfr_id")}}
    monkeypatch.setattr(extraction, "load_form", lambda: form)
    assert extraction.extract("abha_address", "kavita dot p at the rate abdm").value == "kavita.p@abdm"
    assert extraction.extract("hfr_id", "IN 2710 000 123").value == "IN2710000123"
    assert extraction.extract("lgd_code", "563412").value == "563412"


# --- offline HL7 validator (dev / CI only: needs Java, validator_cli.jar and the NRCeS ndhm.in package) ----------

@pytest.mark.skipif(not (os.environ.get("FHIR_VALIDATOR_JAR") and shutil.which("java")),
                    reason="set FHIR_VALIDATOR_JAR (and have java) to validate against the NRCeS profiles")
def test_bundles_pass_the_hl7_validator(client, tmp_path):  # noqa: F811
    _, rid = _record(client)
    files = []
    for kind, b in _export(client, rid, "abdm").json().items():
        p = tmp_path / f"{kind}.json"
        p.write_text(json.dumps(b), encoding="utf-8")
        files.append(str(p))
    p = tmp_path / "fhir.json"
    p.write_text(_export(client, rid, "fhir").text, encoding="utf-8")
    files.append(str(p))
    ig = os.environ.get("FHIR_IG", "ndhm.in#6.5.0")
    out = subprocess.run(["java", "-jar", os.environ["FHIR_VALIDATOR_JAR"], *files, "-version", "4.0.1", "-ig", ig],
                         capture_output=True, text=True, timeout=900)
    assert "*FAILURE*" not in out.stdout and out.returncode == 0, out.stdout[-4000:]
