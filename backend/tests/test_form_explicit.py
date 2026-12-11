"""The form a request works on is explicit: every request path either passes the record's FormSpec or enters its
scope for one call, so nothing silently falls back to the default form. Loaded forms are shared and read-only."""
import copy
import json

import pytest

from app import forms
from app.forms import FormSpec, current_form, get_form, strict_scope

from .test_integration import client, login, read_until  # noqa: F401  (fixture re-use)


def _hdr(t):
    return {"Authorization": f"Bearer {t}"}


def test_a_whole_interview_never_falls_back_to_the_default_form(client):  # noqa: F811
    """Interview over the WebSocket, edit, review, consent, submit, PDF, page images, lists, export: all with the
    default-form fallback switched off. A path that relied on it would fail with "no form given"."""
    asha = login(client)
    sup = login(client, "supervisor", "super123")
    consent = {"screening": True, "share": True, "notice_version": "2026-12-v1", "language": "mr"}
    from .conftest import full_female_answers

    answers = full_female_answers()  # the test's own helper reads the default form: before strict mode
    with strict_scope():
        rid = client.post("/api/sessions", json={"lang": "mr", "consent": consent}, headers=_hdr(asha)).json()["record_id"]
        assert client.get(f"/api/form?record_id={rid}", headers=_hdr(asha)).status_code == 200
        seen: list[dict] = []
        with client.websocket_connect(f"/ws/session/{rid}?token={asha}&lang=mr&conv=auto&mode=auto") as ws:
            read_until(ws, {"question"}, seen)
            ws.send_text(json.dumps({"type": "utterance", "text": "माझं नाव सुनीता पाटील आहे"}))
            read_until(ws, {"answer_extracted"}, seen)
            ws.send_text(json.dumps({"type": "utterance", "text": "माझं वय बावन्न आहे आणि मी स्त्री आहे"}))
            ws.send_text(json.dumps({"type": "ping"}))
            read_until(ws, {"pong"}, seen)
        assert not [e for e in seen if e.get("type") == "error"]
        r = client.patch(f"/api/records/{rid}", headers=_hdr(asha), json={"answers": answers})
        assert r.status_code == 200, r.text
        assert client.get(f"/api/records/{rid}", headers=_hdr(asha)).status_code == 200
        r = client.post(f"/api/records/{rid}/review", headers=_hdr(sup), json={"field_id": "age", "action": "confirm"})
        assert r.status_code == 200, r.text
        assert client.post(f"/api/records/{rid}/submit", headers=_hdr(asha)).status_code == 200
        assert client.get(f"/api/records/{rid}/pdf", headers=_hdr(asha)).status_code == 200
        pages = client.get(f"/api/records/{rid}/pages", headers=_hdr(asha)).json()["pages"]
        assert client.get(f"/api/records/{rid}/pages/{pages[0]}.png", headers=_hdr(asha)).status_code == 200
        for view in ("review", "all", "drafts"):
            assert client.get(f"/api/records?view={view}", headers=_hdr(sup)).status_code == 200
        assert client.get("/api/records/counts", headers=_hdr(sup)).status_code == 200
        for fmt in ("json", "csv", "fhir", "abdm"):
            assert client.get(f"/api/records/{rid}/export?format={fmt}", headers=_hdr(sup)).status_code == 200, fmt
        assert client.get("/api/exports?format=json", headers=_hdr(sup)).status_code == 200


def test_strict_mode_refuses_the_default_form():
    with strict_scope(), pytest.raises(RuntimeError, match="no form given"):
        current_form()
    assert current_form() is not None  # outside: the default form, as before


def test_a_loaded_form_is_shared_and_read_only():
    form = get_form(forms.BUNDLED_DIR)
    assert isinstance(form, FormSpec) and get_form(forms.BUNDLED_DIR) is form  # one object per version folder
    field = form["fields"][0]
    assert form["by_id"][field["id"]] is field  # by_id points at the same (read-only) field
    for change in (lambda: form.__setitem__("x", 1), lambda: field.update(label={}), lambda: form["fields"].append({}),
                   lambda: field.setdefault("new", 1), lambda: form["fields"].pop()):
        with pytest.raises(TypeError, match="read-only"):
            change()
    mine = copy.deepcopy(field)  # a copy is ordinary data
    mine["label"]["en"] = "changed"
    assert type(mine) is dict and field["label"]["en"] != "changed"
    assert json.loads(json.dumps(field)) == copy.deepcopy(field)  # serialises like plain JSON data


def test_old_forms_without_referral_rules_take_them_from_their_own_lexicon(tmp_path):
    raw = json.loads((forms.BUNDLED_DIR / "form.json").read_text(encoding="utf-8"))
    raw["scoring"].pop("actions")
    raw["scoring"].pop("high_risk_above")
    (tmp_path / "form.json").write_text(json.dumps(raw), encoding="utf-8")
    old = get_form(tmp_path)
    assert old["scoring"]["high_risk_above"] == 4 and old["scoring"]["actions"]
    other = {**raw, "form_id": "some_other_form"}
    d = tmp_path / "other"
    d.mkdir()
    (d / "form.json").write_text(json.dumps(other), encoding="utf-8")
    assert "actions" not in get_form(d)["scoring"]  # no lexicon of its own: no borrowed CBAC rules
