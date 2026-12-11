"""Supervisor side of a new form: delete a question, and AI help (Groq) that only suggests and is checked.
The model is faked here: every check below runs without a network."""
import json

import pytest

from app.pdfform import formai, localize
from app.pdfform.store import FormPdfError, delete_draft_field, read_draft

from .test_form_agnostic import fillable_pdf, sup_client  # noqa: F401  (fixture re-use)


def draft_dir(tmp_path):
    form = {"form_id": "survey", "version": "x", "title": {"en": "Village Survey"},
            "sections": [{"id": "form", "title": {"en": "Form"}}, {"id": "a", "title": {"en": "Part A"}}],
            "fields": [
                {"id": "q1", "section": "form", "type": "text", "label": {"en": "1. Name of the person *"},
                 "prompts": {"en": "What is the 1. name of the person *?"}, "pdf": {"label": "1. Name of the person *"}},
                {"id": "q2", "section": "form", "type": "text", "label": {"en": "FOR OFFICE USE ONLY"},
                 "prompts": {"en": "What is the for office use only?"}, "pdf": {"label": "FOR OFFICE USE ONLY"}},
                {"id": "q3", "section": "a", "type": "choice", "scored": True, "label": {"en": "Smoking"},
                 "prompts": {"en": "Smoking?"}, "pdf": {"label": "Smoking"},
                 "options": [{"value": "never", "score": 0, "label": {"en": "Never"}},
                             {"value": "daily", "score": 2, "label": {"en": "Daily"}}]},
                {"id": "q4", "section": "form", "type": "text", "label": {"en": "Visit date"},
                 "prompts": {"en": "What is the visit date?"}, "pdf": {"label": "Visit date"}},
                {"id": "q5", "section": "form", "type": "yesno", "label": {"en": "Pregnant"}, "prompts": {"en": "Pregnant?"},
                 "applies_if": {"field": "q2", "equals": "Y"}, "pdf": {"label": "Pregnant"},
                 "options": [{"value": "Y", "label": {"en": "Yes"}}, {"value": "N", "label": {"en": "No"}}]},
                {"id": "q6", "section": "form", "type": "text", "label": {"en": "Ward"}, "prompts": {"en": "Ward?"},
                 "human": True, "pdf": {"label": "Ward"}},
            ]}
    d = tmp_path / "draft"
    d.mkdir()
    (d / "form.json").write_text(json.dumps(form), encoding="utf-8")
    (d / "layout.json").write_text(json.dumps({f["id"]: {"page": 0} for f in form["fields"]}), encoding="utf-8")
    return d


def fake(replies):
    """A model that answers from `replies` {id: item} for the ids it is asked about (plus whatever extra they add)."""
    seen = []

    def ask(system, user, schema, name, timeout):
        ids = [it["id"] for it in json.loads(user)["items"]]
        seen.append(ids)
        return {"items": [replies[i] for i in ids if i in replies] + replies.get("_extra", [])}

    ask.seen = seen
    return ask


def reply(i, **over):
    base = {"id": i, "keep": True, "reason": "", "label": "", "type": "", "kind": "", "prompt_en": "", "prompt_hi": "",
            "prompt_mr": "", "label_hi": "", "label_mr": "", "worker": False, "options": []}
    return {**base, **over}


def test_grounded_labels_use_only_the_pdfs_words():
    assert formai.grounded("Name of the person", "1. Name of the person *")
    assert not formai.grounded("Full name of the person", "1. Name of the person *")
    assert not formai.grounded("", "Name")


def test_tidy_applies_only_what_passes_the_checks(tmp_path):
    d = draft_dir(tmp_path)
    ask = fake({
        "q1": reply("q1", label="Name of the person", kind="person_name", prompt_en="What is the person's name?",
                    prompt_hi="व्यक्ति का नाम क्या है?", prompt_mr="Vyakticha naav?", label_mr="व्यक्तीचे नाव"),
        "q2": reply("q2", keep=False, reason="office-use heading"),
        "q3": reply("q3", keep=False, type="text", options=[{"value": "daily", "hi": "रोज़", "mr": "दररोज"},
                                                             {"value": "weekly", "hi": "साप्ताहिक", "mr": "साप्ताहिक"}]),
        "q4": reply("q4", label="Date of the visit", type="date", worker=True),
        "_extra": [reply("q99", label="Invented question")],
    })
    stats = formai.tidy_draft(d, ask=ask)
    form, layout, _ = read_draft(d)
    by = {f["id"]: f for f in form["fields"]}
    assert "q6" not in ask.seen[0]  # edited by the supervisor: never sent, never changed
    assert by["q1"]["label"]["en"] == "Name of the person" and by["q1"]["kind"] == "person_name"
    assert by["q1"]["prompts"]["en"] == "What is the person's name?" and by["q1"]["prompts"]["hi"] == "व्यक्ति का नाम क्या है?"
    assert by["q1"]["prompts"].get("mr") != "Vyakticha naav?"  # Marathi in Latin script: not used
    assert by["q1"]["label"]["mr"] == "व्यक्तीचे नाव"
    assert localize.is_machine(form, by["q1"]["prompts"], "en")  # AI wording is marked for review
    assert not by["q2"].get("excluded")  # q5's condition needs it: not switched off
    assert not by["q3"].get("excluded") and by["q3"]["type"] == "choice"  # scored: untouched
    assert [o["value"] for o in by["q3"]["options"]] == ["never", "daily"]  # no option added
    assert by["q3"]["options"][1]["label"]["mr"] == "दररोज"
    assert by["q4"]["label"]["en"] == "Visit date"  # "Date of the visit" adds words: rejected
    assert by["q4"]["type"] == "date" and by["q4"]["answered_by"] == "worker" and by["q4"]["worker_suggested"]
    assert "q99" not in by and set(layout) == {f["id"] for f in form["fields"]}
    assert stats["rejected"] >= 2 and stats["failed"] is False


def test_junk_is_switched_off_not_deleted(tmp_path):
    d = draft_dir(tmp_path)
    form, _, _ = read_draft(d)
    form["fields"] = [f for f in form["fields"] if f["id"] != "q5"]  # nothing depends on q2 any more
    (d / "form.json").write_text(json.dumps(form), encoding="utf-8")
    formai.tidy_draft(d, ask=fake({"q2": reply("q2", keep=False, reason="office-use heading")}))
    q2 = next(f for f in read_draft(d)[0]["fields"] if f["id"] == "q2")
    assert q2["excluded"] and q2["ai_note"] == "office-use heading"


def test_no_reply_leaves_the_form_as_read(tmp_path):
    d = draft_dir(tmp_path)
    before = read_draft(d)[0]
    stats = formai.tidy_draft(d, ask=lambda *a: None)
    after = read_draft(d)[0]
    assert stats["failed"] and [f["label"] for f in after["fields"]] == [f["label"] for f in before["fields"]]


def test_form_ai_is_off_in_mock_mode_or_without_a_key(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "groq_api_key", "k")
    monkeypatch.setattr(settings, "ai_mode", "mock")
    assert not formai.enabled() and formai.groq_translator() is None


def test_groq_translates_what_the_local_model_could_not():
    ask = lambda s, u, sc, n, t: {"items": [{"i": 0, "text": "नाव"}, {"i": 1, "text": "Village"}, {"i": 7, "text": "x"}]}  # noqa: E731
    groq = formai.groq_translator(ask)
    run = localize._chain([lambda texts, *a: {"Ward": "वॉर्ड"}, groq])
    assert run(["Ward", "Name", "Village"], "en", "mr", 10 ** 9) == {"Ward": "वॉर्ड", "Name": "नाव"}  # Latin "Village": not Marathi


def test_delete_a_question(tmp_path):
    d = draft_dir(tmp_path)
    with pytest.raises(FormPdfError, match="depends on this question"):
        delete_draft_field(d, "q2")  # q5's condition
    delete_draft_field(d, "q5")
    delete_draft_field(d, "q2")
    form, layout, _ = read_draft(d)
    assert {"q2", "q5"}.isdisjoint({f["id"] for f in form["fields"]}) and {"q2", "q5"}.isdisjoint(layout)
    with pytest.raises(FormPdfError):
        delete_draft_field(d, "nope")


def test_supervisor_deletes_a_question_of_an_uploaded_draft(sup_client):  # noqa: F811
    c = sup_client
    draft = c.post("/api/forms", content=fillable_pdf(), headers={"X-Filename": "ration.pdf"}).json()
    assert draft["form_ai"] is False and draft["ai"] is None  # mock mode: the upload is as before
    base = f"/api/forms/{draft['form_id']}/versions/{draft['version']}"
    qid = draft["questions"][0]["id"]
    r = c.delete(f"{base}/fields/{qid}")
    assert r.status_code == 200, r.text
    assert qid not in {q["id"] for q in r.json()["questions"]}
    assert c.post(f"{base}/tidy").status_code == 409  # form AI off
    assert c.post(f"{base}/publish").status_code == 200
    assert c.delete(f"{base}/fields/{draft['questions'][1]['id']}").status_code == 422  # published: never changes


def test_upload_can_leave_the_ai_tidy_to_its_own_request(sup_client, monkeypatch):  # noqa: F811
    from app.web import forms as web_forms

    calls = []
    monkeypatch.setattr(web_forms, "_tidy", lambda v, deadline: calls.append(deadline) or {"asked": 1})
    c = sup_client
    assert c.post("/api/forms?ai=0", content=fillable_pdf(), headers={"X-Filename": "a.pdf"}).json()["ai"] is None
    assert calls == []  # the page runs .../tidy next and shows it as its own step
    assert c.post("/api/forms", content=fillable_pdf(), headers={"X-Filename": "b.pdf"}).json()["ai"] == {"asked": 1}
    assert calls == [25.0]
