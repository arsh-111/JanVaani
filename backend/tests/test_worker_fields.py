"""The interviewer's own details (name, badge, district, date...) are filled before the family is asked anything:
from the profile or typed on the start card, never asked aloud and never taken from what the family says."""
import json

import pytest

from app import review
from app.burst import plan_burst, resolve_burst
from app.export import fhir
from app.forms import default_form, spoken, worker_fields
from app.pdfform.build import worker_suggestion
from app.pdfform.store import FormPdfError, _who_answers
from app.session import match_question

from .test_integration import client, login, read_until  # noqa: F401  (fixture re-use)

CBAC_WORKER = {"asha_name", "village", "mpw_anm_name", "sub_centre", "phc", "date"}


def _hdr(t):
    return {"Authorization": f"Bearer {t}"}


@pytest.mark.parametrize("label, expected", [
    ("Name of ASHA", "user.name"),
    ("Name of the Surveyor", "user.name"),
    ("Name of MPW/ANM", "user.mpw_anm_name"),
    ("Badge No.", "user.badge_no"),
    ("Employee ID", "user.badge_no"),
    ("District", "user.district"),
    ("जिल्हा", "user.district"),
    ("तालुका", "user.block"),
    ("Sub Centre", "user.sub_centre"),
    ("Date of survey", "today"),
    ("आशा कार्यकर्तीचे नाव", "user.name"),
    ("Name of head of household", None),
    ("Name", None),
    ("Patient's district", None),
    ("Date of birth", None),
    ("Aadhaar ID no.", None),
])
def test_upload_suggests_interviewer_questions_from_the_label(label, expected):
    assert worker_suggestion(label) == expected


def test_cbac_interviewer_fields_are_never_spoken():
    form = default_form()
    assert {f["id"] for f in worker_fields(form)} == CBAC_WORKER
    assert not any(spoken(form["by_id"][fid]) for fid in CBAC_WORKER)
    assert spoken(form["by_id"]["name"])
    assert match_question("What is the ASHA worker's name?", form)[0] not in CBAC_WORKER


def test_what_the_family_says_never_fills_an_interviewer_field():
    for pointer in (None, "village", "asha_name"):
        plan = plan_burst("Village is Shivapur, my name is Ravi Kumar, age 52", pointer=pointer, answers={}, meta={})
        assert plan is not None
        accepted = {a.field_id for a in resolve_burst(plan, answers={}, meta={}, confidence=0.96, spans=[]).accepted}
        assert accepted and not accepted & CBAC_WORKER


def test_start_card_lists_interviewer_questions_with_profile_values(client):  # noqa: F811
    t = login(client)
    r = client.get("/api/sessions/worker-details", headers=_hdr(t))
    assert r.status_code == 200, r.text
    got = {f["field_id"]: f for f in r.json()["fields"]}
    assert set(got) == CBAC_WORKER
    assert got["village"]["value"] == "Shivapur (demo)" and got["village"]["can_remember"]
    assert got["date"]["value"] and not got["date"]["can_remember"]


def test_new_interview_stores_the_interviewer_details_first(client):  # noqa: F811
    t = login(client)
    rid = client.post("/api/sessions", json={"lang": "en"}, headers=_hdr(t)).json()["record_id"]  # older client
    rec = client.get(f"/api/records/{rid}", headers=_hdr(t)).json()
    by = {i["field_id"]: i for i in rec["items"]}
    assert by["village"]["value"] == "Shivapur (demo)" and by["village"]["status"] == "prefilled"
    assert by["village"]["worker"] and not by["name"]["worker"]
    seen: list[dict] = []
    with client.websocket_connect(f"/ws/session/{rid}?token={t}&lang=en&conv=en&mode=auto") as ws:
        read_until(ws, {"question"}, seen)
    first = next(e for e in seen if e["type"] == "question")
    assert first["field_id"] not in CBAC_WORKER  # the family is asked their own questions, starting with theirs


def test_typed_details_are_kept_and_remembered_and_a_cleared_one_is_flagged(client):  # noqa: F811
    t = login(client)
    body = {"lang": "en", "remember": True,
            "worker_values": {"village": "Kothrud", "phc": "", "asha_name": "Sunita Demo"}}
    rid = client.post("/api/sessions", json=body, headers=_hdr(t)).json()["record_id"]
    by = {i["field_id"]: i for i in client.get(f"/api/records/{rid}", headers=_hdr(t)).json()["items"]}
    assert by["village"]["value"] == "Kothrud" and by["village"]["status"] == "manual"
    assert by["phc"]["value"] is None and by["phc"]["needs_look"] == "missing"  # flagged, not blocking
    assert by["mpw_anm_name"]["value"] == "Rekha Demo (ANM)"  # not on the card: the profile's value
    me = client.get("/api/auth/me", headers=_hdr(t)).json()
    assert me["profile"]["village"] == "Kothrud" and me["profile"]["phc"] == "Wadgaon PHC (demo)"


def test_an_invalid_typed_detail_is_refused(client):  # noqa: F811
    t = login(client)
    r = client.post("/api/sessions", json={"lang": "en", "worker_values": {"date": "not a date"}}, headers=_hdr(t))
    assert r.status_code == 422 and r.json()["detail"]["field_id"] == "date"


def test_badge_and_district_are_set_by_a_supervisor_only(client):  # noqa: F811
    t, sup = login(client), login(client, "supervisor", "super123")
    assert client.patch("/api/auth/me/profile", json={"village": "Kothrud"}, headers=_hdr(t)).status_code == 200
    r = client.patch("/api/auth/me/profile", json={"badge_no": "B-12"}, headers=_hdr(t))
    assert r.status_code == 403 and r.json()["detail"]["code"] == "profile_supervisor_only"
    assert client.patch("/api/auth/me/profile", json={"pw_version": 9}, headers=_hdr(t)).status_code == 422
    e = client.post("/api/asha-emails", json={"email": "new.worker@example.org", "full_name": "New Worker",
                                              "district": "Pune", "badge_no": "B-7"}, headers=_hdr(sup)).json()
    assert e["profile"] == {"district": "Pune", "badge_no": "B-7"}
    r = client.patch(f"/api/asha-emails/{e['id']}/profile", json={"badge_no": "B 7!"}, headers=_hdr(sup))
    assert r.status_code == 422
    r = client.patch(f"/api/asha-emails/{e['id']}/profile", json={"badge_no": "B-8", "district": ""}, headers=_hdr(sup))
    assert r.status_code == 200 and r.json()["profile"] == {"badge_no": "B-8"}


def test_supervisor_sets_who_answers_a_draft_question():
    f = {"id": "q", "type": "text", "worker_suggested": True, "answered_by": "worker"}
    _who_answers(f, {"prefill": "user.badge_no"}, fixed=False)
    assert f == {"id": "q", "type": "text", "answered_by": "worker", "prefill": "user.badge_no"}
    _who_answers(f, {"answered_by": "respondent"}, fixed=False)
    assert f == {"id": "q", "type": "text"}
    with pytest.raises(FormPdfError):
        _who_answers({"id": "s", "type": "yesno"}, {"answered_by": "worker"}, fixed=True)  # scored: the family's
    with pytest.raises(FormPdfError):
        _who_answers({"id": "d", "type": "text"}, {"answered_by": "worker", "prefill": "today"}, fixed=False)
    with pytest.raises(FormPdfError):
        _who_answers({"id": "x", "type": "text"}, {"answered_by": "worker", "prefill": "user.password"}, fixed=False)


def test_fhir_author_is_the_interviewer_with_their_badge():
    doc = {"record": {"id": "r1", "submitted_at": None}, "form": {"form_id": "cbac", "questionnaire": "q"},
           "answers": [], "collector": {"name": "Sunita Demo", "badge_no": "B-8"}}
    qr = fhir.questionnaire_response(doc)
    assert qr["author"] == {"reference": "#collector", "display": "Sunita Demo"}
    assert qr["contained"][0]["identifier"][0]["value"] == "B-8"
    assert "author" in fhir.questionnaire_response({**doc, "collector": {"name": "Sunita Demo"}})


def test_review_does_not_flag_details_taken_from_the_profile():
    form = default_form()
    meta = {fid: {"status": "prefilled", "confidence": 1.0} for fid in CBAC_WORKER}
    answers = {"asha_name": "Sunita Demo", "village": "Shivapur", "mpw_anm_name": "Rekha Demo", "sub_centre": "Shivapur SC",
               "phc": "Wadgaon PHC", "date": "2026-12-11"}
    assert not {o["field_id"] for o in review.open_items(answers, meta, form)} & CBAC_WORKER
    assert json.dumps(answers)  # plain JSON: stored on the record as is
