"""P1: forms other than the CBAC. Fillable PDFs, table forms without scoring, "Label: ____" forms, scanned forms
(OCR pathway), declarative conditions / derived values / scoring, new field types, and draft -> review -> publish."""
import json

import pytest

pymupdf = pytest.importorskip("pymupdf")

from app import extraction  # noqa: E402
from app.forms import apply_rules, condition_met, describe_condition, reload_form  # noqa: E402
from tests.conftest import login  # noqa: E402
from app.pdfform.analyze import analyze  # noqa: E402
from app.pdfform.build import build, field_type_from_label  # noqa: E402
from app.pdfform.store import bundled_pdf  # noqa: E402
from app.validation import validate_value, verhoeff_ok  # noqa: E402

from .test_integration import read_until  # noqa: E402


# ------------------------------------------------------------------ synthetic PDFs (no real form, no real person)
def fillable_pdf() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 50), "Household Ration Card Application", fontsize=15)
    y = 90
    for name, label in [("full_name", "Full name"), ("dob", "Date of birth"), ("pin", "PIN code"),
                        ("email", "Email address"), ("mobile", "Mobile number"), ("members", "Number of family members")]:
        page.insert_text((50, y + 13), label, fontsize=11)
        w = pymupdf.Widget()
        w.field_type, w.field_name, w.rect = pymupdf.PDF_WIDGET_TYPE_TEXT, name, pymupdf.Rect(220, y, 470, y + 18)
        page.add_widget(w)
        y += 30
    page.insert_text((50, y + 10), "Has an existing card", fontsize=11)
    w = pymupdf.Widget()
    w.field_type, w.field_name, w.rect = pymupdf.PDF_WIDGET_TYPE_CHECKBOX, "has_card", pymupdf.Rect(220, y, 232, y + 12)
    page.add_widget(w)
    y += 30
    page.insert_text((50, y + 13), "Category", fontsize=11)
    w = pymupdf.Widget()
    w.field_type, w.field_name, w.rect = pymupdf.PDF_WIDGET_TYPE_COMBOBOX, "category", pymupdf.Rect(220, y, 400, y + 18)
    w.choice_values = ["APL", "BPL", "Antyodaya"]
    page.add_widget(w)
    y += 34
    page.insert_text((50, y + 10), "Gender", fontsize=11)
    for x, txt in [(220, "Female"), (320, "Male")]:
        w = pymupdf.Widget()
        w.field_type, w.field_name, w.rect = pymupdf.PDF_WIDGET_TYPE_RADIOBUTTON, "gender", pymupdf.Rect(x, y, x + 12, y + 12)
        page.add_widget(w)
        page.insert_text((x + 16, y + 10), txt, fontsize=11)
    return doc.tobytes()


def table_pdf() -> bytes:
    """A ruled two-column table form, no scores, no notes."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 50), "Scholarship Application Form", fontsize=15)
    rows = ["Name of applicant", "Village", "Age", "Mobile number", "Name of school"]
    x0, x1, x2, y = 50, 250, 540, 80
    for label in rows:
        page.draw_rect(pymupdf.Rect(x0, y, x1, y + 24), color=(0, 0, 0), width=0.8)
        page.draw_rect(pymupdf.Rect(x1, y, x2, y + 24), color=(0, 0, 0), width=0.8)
        page.insert_text((x0 + 4, y + 16), label, fontsize=10)
        y += 24
    return doc.tobytes()


def lines_pdf() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 50), "Village Meeting Attendance", fontsize=15)
    page.insert_text((50, 100), "Name: ______________________   Age: ______", fontsize=11)
    page.insert_text((50, 130), "Village:", fontsize=11)
    page.insert_text((50, 160), "This paragraph explains the purpose of the meeting and is not a question at all.", fontsize=9)
    return doc.tobytes()


def scanned_pdf() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), 0)
    pix.clear_with(200)
    page.insert_image(page.rect, pixmap=pix)
    return doc.tobytes()


# ------------------------------------------------------------------ declarative rules
def test_conditions_and_descriptions():
    a = {"sex": "F", "age": 52}
    assert condition_met({"field": "sex", "equals": "F"}, a) and not condition_met({"field": "sex", "equals": "M"}, a)
    assert condition_met({"field": "sex", "in": ["F", "O"]}, a)
    assert condition_met({"all": [{"field": "age", "gte": 30}, {"field": "age", "lte": 60}]}, a)
    assert not condition_met({"any": [{"field": "age", "lte": 18}, {"not": {"field": "sex", "equals": "F"}}]}, a)
    assert not condition_met({"field": "sex", "not_equals": "M"}, {})  # unanswered never satisfies a comparison
    assert condition_met({"field": "telephone", "answered": False}, a)
    assert describe_condition({"field": "sex", "equals": "F"}) == "Sex = Female"


def test_derived_and_dropped_answers_follow_the_form_rules():
    ans = {"age": 52, "sex": "M", "b2_breast_lump": "Y", "b1_fits": "N"}
    meta = {"b2_breast_lump": {"status": "ok"}}
    dropped = apply_rules(ans, meta)
    assert ans["a1_age"] == 2  # derived from age by the form's bands, not by code naming a1_age
    assert "b2_breast_lump" in dropped and "b2_breast_lump" not in ans and "b2_breast_lump" not in meta
    ans = {"b2_breast_lump": "Y"}  # sex not known yet: nothing is dropped
    assert apply_rules(ans) == [] and ans == {"b2_breast_lump": "Y"}


def test_cbac_actions_come_from_the_form_definition():
    from app.forms import load_form
    from app.scoring import compute

    sc = load_form()["scoring"]
    assert sc["enabled"] and [a["id"] for a in sc["actions"]] == ["risk_high", "refer_mo", "tb_sputum", "tb_tracing"]
    r = compute({"age": 55, "a2_tobacco": "daily", "b1_cough_2wk": "Y"})
    assert r["enabled"] and r["total"] == 4 and set(r["actions"]) == {"refer_mo", "tb_sputum"}
    assert r["action_texts"]["tb_sputum"]["en"].startswith("Sputum sample")


# ------------------------------------------------------------------ new field types
def test_verhoeff_pincode_email():
    assert verhoeff_ok("2363") and verhoeff_ok("234567890124") and not verhoeff_ok("234567890125")
    assert extraction.extract("telephone", "x").status == "none"
    assert field_type_from_label("PIN code") == ("pincode", None)
    assert field_type_from_label("Email address") == ("email", None)
    assert field_type_from_label("Date of birth") == ("date", None)
    assert field_type_from_label("Number of family members") == ("int", None)
    assert field_type_from_label("Name of school") == ("text", "facility")
    assert field_type_from_label("Village") == ("text", "place")
    assert field_type_from_label("Father's name") == ("text", "person_name")


# ------------------------------------------------------------------ reading other PDFs
def test_fillable_pdf_fields_types_and_options():
    form, layout, report = build(analyze(fillable_pdf()))
    by = {f["label"]["en"]: f for f in form["fields"]}
    assert form["title"]["en"] == "Household Ration Card Application" and form["form_id"] != "cbac"
    assert not form["scoring"]["enabled"] and form["scoring"]["actions"] == []
    assert report["summary"]["fillable"] is True
    assert by["Date of birth"]["type"] == "date" and by["PIN code"]["type"] == "pincode"
    assert by["Email address"]["type"] == "email" and by["Mobile number"]["type"] == "phone"
    assert by["Number of family members"]["type"] == "int"
    assert by["Full name"]["kind"] == "person_name"
    assert by["Has an existing card"]["type"] == "yesno" and not by["Has an existing card"]["required"]
    assert [o["label"]["en"] for o in by["Category"]["options"]] == ["APL", "BPL", "Antyodaya"]
    assert [o["label"]["en"] for o in by["Gender"]["options"]] == ["Female", "Male"]
    assert all(layout[f["id"]]["kind"] == "widget" for f in form["fields"])
    assert not any(f.get("prefill") or f.get("validation", {}).get("warn_below") for f in form["fields"])


def test_table_form_without_scoring():
    form, layout, report = build(analyze(table_pdf()))
    by = {f["label"]["en"]: f for f in form["fields"]}
    assert list(by) == ["Name of applicant", "Village", "Age", "Mobile number", "Name of school"]
    assert by["Age"]["type"] == "int" and by["Mobile number"]["type"] == "phone"
    assert by["Name of school"]["kind"] == "facility"
    assert not form["scoring"]["enabled"] and form["scoring"]["high_risk_above"] is None
    assert not any(w.startswith("No 'score above") for w in report["warnings"])


def test_label_line_form():
    a = analyze(lines_pdf())
    assert [it["label"] for it in a["items"]] == ["Name", "Age", "Village"]
    form, _, _ = build(a)
    assert [f["type"] for f in form["fields"]] == ["text", "int", "text"]


def test_scanned_pdf_without_ocr_is_reported(monkeypatch):
    monkeypatch.setenv("OCR_ENABLED", "false")
    a = analyze(scanned_pdf())
    assert not a["items"] and a["ocr"] == {"needed": True, "available": False, "pages": []}


def test_scanned_pdf_with_ocr_is_read(monkeypatch):
    """OCR pathway: the recognised words go through the same readers (Tesseract replaced by a stub here)."""
    from app.pdfform import analyze as an

    def fake_ocr(page):
        page.insert_text((50, 100), "Name: ______________", fontsize=11)
        page.insert_text((50, 130), "Mobile number: ___________", fontsize=11)
        return page.get_textpage()

    monkeypatch.setattr(an, "ocr_textpage", fake_ocr)
    a = analyze(scanned_pdf())
    assert [it["label"] for it in a["items"]] == ["Name", "Mobile number"] and a["ocr"]["pages"] == [0]
    form, _, report = build(a)
    assert any("read with OCR" in w for w in report["warnings"]) and report["summary"]["ocr_pages"] == [1]


def test_cbac_scanned_cover_pages_are_not_ocrd(monkeypatch):
    from app.pdfform import analyze as an

    called = []
    monkeypatch.setattr(an, "ocr_textpage", lambda p: called.append(p) or None)
    a = analyze(bundled_pdf().read_bytes())
    assert called == [] and not a["ocr"]["needed"] and len(a["items"]) > 40


def test_fill_fillable_pdf(tmp_path):
    from app.forms import form_scope, load_form
    from app.pdfform.fill import render_record
    from app.pdfform.store import ingest

    ingest(fillable_pdf(), "ration.pdf", target=tmp_path / "v1")
    with form_scope(tmp_path / "v1"):
        ids = {f["label"]["en"]: f["id"] for f in load_form()["fields"]}
        out = pymupdf.open(stream=render_record({ids["Full name"]: "Kavita Pawar", ids["PIN code"]: "411001",
                                                 ids["Date of birth"]: "1980-04-02", ids["Has an existing card"]: "Y",
                                                 ids["Category"]: "bpl", ids["Gender"]: "male",
                                                 ids["Mobile number"]: "रमेश"}), filetype="pdf")
    vals = {w.field_name: w.field_value for w in out[0].widgets()}
    assert vals["full_name"] == "Kavita Pawar" and vals["pin"] == "411001" and vals["dob"] == "02/04/1980"
    assert vals["has_card"] not in ("Off", False, None, "") and vals["category"] == "BPL"
    radios = {round(w.rect.x0): w.field_value for w in out[0].widgets() if w.field_name == "gender"}
    assert radios[320] not in ("Off", False)  # "Male" set (test radios share one on-state, so only this is checked)
    assert "रमेश" in out[0].get_text()  # Devanagari drawn on the page (form fonts cannot show it)


# ------------------------------------------------------------------ the form library over the API
@pytest.fixture()
def sup_client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import config

    monkeypatch.setattr(config.settings, "database_url", f"sqlite:///{tmp_path / 'd.db'}")
    monkeypatch.setenv("FORM_STORE", str(tmp_path / "forms"))
    from app.main import app

    with TestClient(app) as c:
        c.headers.update(login(c))
        yield c


def _publish(c, pdf: bytes, name: str) -> dict:
    draft = c.post("/api/forms", content=pdf, headers={"X-Filename": name})
    assert draft.status_code == 200, draft.text
    d = draft.json()
    r = c.post(f"/api/forms/{d['form_id']}/versions/{d['version']}/publish")
    assert r.status_code == 200, r.text
    return r.json()


def test_interview_on_a_form_without_scoring(sup_client):
    c = sup_client
    form_id = _publish(c, table_pdf(), "scholarship.pdf")["form_id"]
    h = login(c, "asha", "asha123")
    assert form_id in {f["form_id"] for f in c.get("/api/forms", headers=h).json()}  # listed for the worker
    ids = {f["label"]["en"]: f["id"] for f in c.get(f"/api/form?form_id={form_id}").json()["fields"]}
    started = c.post("/api/sessions", json={"lang": "en", "form_id": form_id}, headers=h).json()
    rid, token = started["record_id"], h["Authorization"].split()[1]
    assert started["form_id"] == form_id and started["form_version"] == 1
    seen: list[dict] = []
    with c.websocket_connect(f"/ws/session/{rid}?token={token}&lang=en&conv=en&mode=auto") as ws:
        read_until(ws, {"question"}, seen)
        for label, said in [("Age", "I am 42 years old"), ("Name of applicant", "my name is Kavita Pawar")]:
            ws.send_text(json.dumps({"type": "goto", "field_id": ids[label]}))
            read_until(ws, {"question"}, seen)
            ws.send_text(json.dumps({"type": "utterance", "text": said}))
            ev = read_until(ws, {"answer_extracted", "validation_failed"}, seen)
            assert ev["type"] == "answer_extracted", ev  # the age no longer crashes on a missing a1_age
        ws.send_text(json.dumps({"type": "finish", "force": True}))
        done = read_until(ws, {"done"}, seen)
    assert done["score"]["enabled"] is False and done["score"]["actions"] == []
    assert done["answers"][ids["Age"]] == 42 and done["answers"][ids["Name of applicant"]] == "Kavita Pawar"
    rows = c.get("/api/records?view=all").json()
    assert rows[0]["name"] == "Kavita Pawar" and rows[0]["score"] is None and rows[0]["form_id"] == form_id
    rec = c.get(f"/api/records/{rid}").json()  # read with its own form, not the default CBAC
    assert rec["form"]["form_id"] == form_id and {i["field_id"] for i in rec["items"]} <= set(ids.values())
    assert c.get(f"/api/form?record_id={rid}", headers=h).json()["form_id"] == form_id
    assert c.get(f"/api/records/{rid}/pdf?token={token}").content[:4] == b"%PDF"


def test_draft_review_and_publish(sup_client):
    c = sup_client
    draft = c.post("/api/forms", content=fillable_pdf(), headers={"X-Filename": "ration.pdf"}).json()
    assert draft["draft"] is True and draft["status"] == "draft"
    base = f"/api/forms/{draft['form_id']}/versions/{draft['version']}"
    assert c.get("/api/form").json()["form_id"] == "cbac"  # interviews never see a draft
    assert draft["form_id"] not in {f["form_id"] for f in c.get("/api/forms", headers=login(c, "asha", "asha123")).json()}
    q = {x["label"]: x for x in draft["questions"]}
    name, email, cat, card = q["Full name"]["id"], q["Email address"]["id"], q["Category"]["id"], q["Has an existing card"]["id"]
    r = c.patch(f"{base}/fields/{name}", json={"label": {"en": "Applicant's full name", "mr": "अर्जदाराचे पूर्ण नाव"},
                                               "prompts": {"en": "What is the applicant's full name?"},
                                               "required": True})
    assert r.status_code == 200, r.text
    assert c.patch(f"{base}/fields/{email}", json={"type": "text"}).status_code == 200
    assert c.patch(f"{base}/fields/{email}", json={"include": False}).status_code == 200
    r = c.patch(f"{base}/fields/{cat}", json={"options": [{"value": "apl", "label": {"en": "APL card"}},
                                                          {"value": "bpl", "label": {"en": "BPL card"}},
                                                          {"label": {"en": "No card yet"}}]})
    assert r.status_code == 200, r.text
    assert c.patch(f"{base}/fields/{card}", json={"type": "text"}).status_code == 422  # yes/no stays yes/no
    assert c.patch(f"{base}/fields/{name}", json={"label": {"mr": "x"}}).status_code == 422  # English needed
    info = c.post(f"{base}/publish").json()
    by = {x["id"]: x for x in info["questions"]}
    assert email not in by and by[name]["label"] == "Applicant's full name" and by[name]["required"]
    assert by[name]["labels"]["mr"] == "अर्जदाराचे पूर्ण नाव"
    assert [o["label"] for o in by[cat]["options"]] == ["APL card", "BPL card", "No card yet"]
    assert c.patch(f"{base}/fields/{name}", json={"required": False}).status_code == 422  # published = frozen
    assert c.get(f"/api/form?form_id={draft['form_id']}").json()["title"]["en"] == "Household Ration Card Application"
    assert c.get("/api/form").json()["form_id"] == "cbac"  # the default form is still the CBAC
    audit = [a["action"] for a in c.get("/api/audit").json()]
    assert {"form_upload", "form_draft_edit", "form_publish"} <= set(audit)
    # the supervisor's Marathi is remembered: the next upload of a form with the same wording starts translated
    again = c.post("/api/forms", content=fillable_pdf(), headers={"X-Filename": "ration2.pdf"}).json()
    assert again["version"] == 2 and again["status"] == "draft"
    assert {x["label"]: x for x in again["questions"]}["Full name"]["labels"]["en"] == "Full name"
    # editing a published version: a new draft copy (v3 after the v2 draft is discarded)
    assert c.delete(f"/api/forms/{draft['form_id']}/versions/2").status_code == 204
    copy = c.post(f"{base}/edit").json()
    assert copy["version"] == 2 and copy["status"] == "draft" and {x["id"] for x in copy["questions"]} == set(by)
    assert c.post(f"{base}/edit").status_code == 409  # one draft at a time


def test_remembered_translation_is_reused(sup_client):
    c = sup_client
    d = c.post("/api/forms", content=fillable_pdf(), headers={"X-Filename": "ration.pdf"}).json()
    base = f"/api/forms/{d['form_id']}/versions/{d['version']}"
    fid = {x["label"]: x for x in d["questions"]}["Full name"]["id"]
    c.patch(f"{base}/fields/{fid}", json={"label": {"en": "Full name", "mr": "पूर्ण नाव", "hi": "पूरा नाम"}})
    c.delete(base)
    again = c.post("/api/forms", content=fillable_pdf(), headers={"X-Filename": "ration.pdf"}).json()
    q = {x["label"]: x for x in again["questions"]}["Full name"]
    assert q["labels"]["mr"] == "पूर्ण नाव" and q["labels"]["hi"] == "पूरा नाम" and "mr" not in q["untranslated"]
    r = c.post(f"/api/forms/{again['form_id']}/versions/{again['version']}/translate").json()
    assert r["translation"]["model_installed"] is False  # no local model in tests: nothing machine-made, no API call


def test_publish_refuses_a_kept_question_that_depends_on_an_excluded_one(sup_client):
    c = sup_client
    d = c.post("/api/forms", content=bundled_pdf().read_bytes()).json()
    assert d["form_id"] == "cbac" and d["version"] == 2  # the CBAC again: a new version of the built-in form
    base = f"/api/forms/cbac/versions/2"
    assert c.patch(f"{base}/fields/sex", json={"include": False}).status_code == 200
    r = c.post(f"{base}/publish")
    assert r.status_code == 422 and "depends on an excluded question" in r.json()["detail"]
    assert c.delete(base).status_code == 204
    assert c.get(base).status_code == 404
    assert c.get("/api/forms/cbac/versions/1").json()["status"] == "published"


def test_archived_form_is_hidden_from_workers(sup_client):
    c = sup_client
    form_id = _publish(c, table_pdf(), "scholarship.pdf")["form_id"]
    h = login(c, "asha", "asha123")
    assert c.post(f"/api/forms/{form_id}/archive", json={"archived": True}).json()["status"] == "archived"
    assert form_id not in {f["form_id"] for f in c.get("/api/forms", headers=h).json()}
    assert c.post("/api/sessions", json={"form_id": form_id}, headers=h).status_code == 404
    assert form_id in {f["form_id"] for f in c.get("/api/forms").json()}  # the supervisor still sees it
