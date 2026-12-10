"""Supervisor workflow for an uploaded form: review what was read, add what the reader missed, then translate the
form once into the two languages it is not printed in (en / hi / mr)."""
import json

import pytest

from app.pdfform import localize

pymupdf = pytest.importorskip("pymupdf")

from .test_form_agnostic import fillable_pdf, sup_client  # noqa: E402,F401  (fixture re-used)


def _form(texts: dict[str, str]) -> dict:
    """A stored questionnaire whose printed wording (in every slot, as the build leaves it) is `texts`."""
    same = lambda s: {"en": s, "mr": s, "hi": s}  # noqa: E731
    return {
        "version": "pdf-test", "title": same(texts["title"]), "short_title": same(texts["title"]),
        "sections": [{"id": "s1", "title": same(texts["section"])}],
        "fields": [{"id": "name", "section": "s1", "type": "text", "label": same(texts["label"]),
                    "prompts": same(texts["prompt"])},
                   {"id": "own", "section": "s1", "type": "choice", "label": same(texts["choice"]), "prompts": same(texts["choice"]),
                    "options": [{"value": "a", "label": same(texts["yes"])}, {"value": "b", "label": same(texts["no"])}]}],
    }


MARATHI = {"title": "आरोग्य तपासणी फॉर्म", "section": "कुटुंबाची माहिती", "label": "पूर्ण नाव",
           "prompt": "तुमचे पूर्ण नाव काय आहे?", "choice": "स्वतःचे घर आहे का", "yes": "होय, आहे", "no": "नाही"}
HINDI = {"title": "स्वास्थ्य जाँच फ़ॉर्म", "section": "परिवार की जानकारी", "label": "पूरा नाम",
         "prompt": "आपका पूरा नाम क्या है?", "choice": "क्या अपना घर है", "yes": "हाँ, है", "no": "नहीं"}
ENGLISH = {"title": "Health check form", "section": "Family details", "label": "Full name",
           "prompt": "What is your full name?", "choice": "Owns a house", "yes": "Owned outright", "no": "Rented flat"}


def _write(tmp_path, form) -> object:
    (tmp_path / "form.json").write_text(json.dumps(form, ensure_ascii=False), encoding="utf-8")
    return tmp_path


def _read(d) -> dict:
    return json.loads((d / "form.json").read_text(encoding="utf-8"))


def fake_out(src: str, tgt: str, text: str) -> str:
    """English output is Latin (as a real translation would be); Devanagari output keeps the text, tagged."""
    return f"en {src} {sum(map(ord, text))}" if tgt == "en" else f"[{src}>{tgt}] {text}"


class FakeTranslator:
    """Stands in for the local model: tags each text with its direction, records what was asked."""

    def __init__(self, only: set[tuple[str, str]] | None = None) -> None:
        self.calls: list[tuple[str, str, int]] = []
        self.only = only

    def __call__(self, texts, src, tgt, deadline):
        self.calls.append((src, tgt, len(texts)))
        if self.only is not None and (src, tgt) not in self.only:
            return {}
        return {t: fake_out(src, tgt, t) for t in texts}


@pytest.mark.parametrize("texts,src", [(MARATHI, "mr"), (HINDI, "hi"), (ENGLISH, "en")])
def test_source_language_is_detected(texts, src):
    assert localize.detect_source(_form(texts))["source_lang"] == src


@pytest.mark.parametrize("texts,src,targets", [(MARATHI, "mr", {"en", "hi"}), (HINDI, "hi", {"en", "mr"}),
                                               (ENGLISH, "en", {"mr", "hi"})])
def test_one_time_translation_into_the_other_two_languages(db, tmp_path, texts, src, targets):
    d = _write(tmp_path, _form(texts))
    fake = FakeTranslator()
    with db.get_db() as s:
        stats = localize.translate_draft(s, d, translator=fake)
    assert stats["source_lang"] == src and stats["remaining"] == 0
    assert {(a, b) for a, b, _ in fake.calls} == {(src, t) for t in targets}  # only from the printed language
    form = _read(d)
    label = form["fields"][0]["label"]
    assert label[src] == texts["label"]  # the printed wording stays, in its own language's slot
    for t in targets:
        assert label[t] == fake_out(src, t, texts["label"])
        assert localize.is_machine(form, label, t)  # marked for the supervisor to check
    assert all(form["fields"][1]["options"][0]["label"][t] == fake_out(src, t, texts["yes"]) for t in targets)
    # one-time: a second run finds nothing missing and asks the translator nothing
    again = FakeTranslator()
    with db.get_db() as s:
        assert localize.translate_draft(s, d, translator=again)["remaining"] == 0
    assert again.calls == []


def test_partial_translation_keeps_the_rest_flagged(db, tmp_path):
    """Sarvam gives English but not Hindi: the Hindi slot still holds the Marathi copy and stays 'untranslated';
    the next run translates Hindi from the printed Marathi, not from the machine English."""
    d = _write(tmp_path, _form(MARATHI))
    with db.get_db() as s:
        stats = localize.translate_draft(s, d, translator=FakeTranslator(only={("mr", "en")}))
    form = _read(d)
    label = form["fields"][0]["label"]
    assert label["en"] == fake_out("mr", "en", MARATHI["label"]) and label["mr"] == MARATHI["label"]
    assert localize.missing_langs(label, form) == ["hi"] and stats["remaining"] > 0
    # the next run picks up from the translation memory (English already there) and finishes Hindi
    fake = FakeTranslator()
    with db.get_db() as s:
        assert localize.translate_draft(s, d, translator=fake)["remaining"] == 0
    assert {(a, b) for a, b, _ in fake.calls} == {("mr", "hi")}


def test_supervisor_wording_is_never_overwritten(db, tmp_path):
    form = _form(ENGLISH)
    form["fields"][0]["label"]["mr"] = "अर्जदाराचे नाव"  # typed by the supervisor
    d = _write(tmp_path, form)
    with db.get_db() as s:
        localize.translate_draft(s, d, translator=FakeTranslator())
    assert _read(d)["fields"][0]["label"]["mr"] == "अर्जदाराचे नाव"


def test_without_the_local_model_nothing_is_translated(db, tmp_path, monkeypatch):
    from app import mt

    monkeypatch.setenv("MT_MODEL_DIR", str(tmp_path / "none-a"))
    monkeypatch.setenv("MT_INDIC_EN_DIR", str(tmp_path / "none-b"))
    d = _write(tmp_path, _form(MARATHI))
    with db.get_db() as s:
        stats = localize.translate_draft(s, d)
    assert stats["model_installed"] is False and stats["machine"] == 0 and stats["remaining"] > 0
    assert mt.translate(["नाव"], "mr", "en") == [None]


def test_translation_never_calls_an_external_service(db, tmp_path, monkeypatch):
    """Real AI mode with every API key set: the form is still translated by the local model only, and any attempt to
    open a network connection fails the test."""
    import socket

    from app import config, mt

    monkeypatch.setattr(config.settings, "ai_mode", "real", raising=False)
    monkeypatch.setattr(config.settings, "sarvam_api_key", "test-key", raising=False)

    def no_network(*a, **k):
        raise AssertionError("translation tried to reach the network")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(socket, "create_connection", no_network)
    asked: list[tuple[str, str]] = []

    def local(texts, src, tgt, beam_size=4):
        asked.append((src, tgt))
        return [fake_out(src, tgt, t) for t in texts]

    monkeypatch.setattr(mt, "available", lambda direction=None: True)
    monkeypatch.setattr(mt, "translate", local)
    d = _write(tmp_path, _form(MARATHI))
    with db.get_db() as s:
        stats = localize.translate_draft(s, d)
    assert stats["remaining"] == 0 and stats["machine"] > 0
    assert set(asked) == {("mr", "en"), ("mr", "hi")}  # Marathi source: both other languages, locally
    from app.providers import sarvam

    assert not hasattr(sarvam, "translate_texts")


def test_marathi_to_hindi_pivots_through_english(monkeypatch):
    from app import mt

    seen: list[tuple[str, list[str]]] = []

    def run(direction, texts, src, tgt, beam_size):
        seen.append((direction, list(texts)))
        return [f"<{tgt}>{t}" if t != "skip" else None for t in texts]

    monkeypatch.setattr(mt, "_run", run)
    assert mt.translate(["नाव", "skip"], "mr", "hi") == ["<hi><en>नाव", None]
    assert [d for d, _ in seen] == ["indic-en", "en-indic"] and seen[1][1] == ["<en>नाव"]


def test_supervisor_adds_a_missing_question(sup_client):  # noqa: F811
    c = sup_client
    d = c.post("/api/forms", content=fillable_pdf(), headers={"X-Filename": "ration.pdf"}).json()
    base = f"/api/forms/{d['form_id']}/versions/{d['version']}"
    n = len(d["questions"])
    r = c.post(f"{base}/fields", json={"label": {"en": "Aadhaar number"}, "type": "identifier"})
    assert r.status_code == 200, r.text
    v = r.json()
    q = next(x for x in v["questions"] if x["id"] == v["added_id"])
    assert len(v["questions"]) == n + 1 and q["added"] and q["section"] == "Additional questions"
    assert q["prompt"]["en"] == "Aadhaar number?" and set(q["untranslated"]) == {"hi", "mr"}
    # Marathi only: the typed wording is the printed wording; English and Hindi are left to translation
    r = c.post(f"{base}/fields", json={"label": {"mr": "रेशन कार्डचा रंग"}, "type": "choice",
                                       "options": [{"label": {"mr": "पिवळा"}}, {"label": {"mr": "केशरी"}}]})
    assert r.status_code == 200, r.text
    q2 = next(x for x in r.json()["questions"] if x["id"] == r.json()["added_id"])
    assert set(q2["untranslated"]) == {"en", "hi"} and len(q2["options"]) == 2
    assert c.post(f"{base}/fields", json={"label": {"en": "X"}, "type": "derived"}).status_code == 422
    assert c.post(f"{base}/fields", json={"label": {"en": "Colour"}, "type": "choice",
                                          "options": [{"label": {"en": "Red"}}]}).status_code == 422
    assert c.post(f"{base}/fields", json={"label": {"en": ""}}).status_code == 422
    assert "form_draft_add" in {a["action"] for a in c.get("/api/audit").json()}
    # printed on an extra page of the filled PDF, identifier masked
    token = c.headers["Authorization"].removeprefix("Bearer ")
    pdf = pymupdf.open(stream=c.get(f"{base}/sample.pdf?token={token}").content, filetype="pdf")
    last = pdf[-1].get_text()
    assert "Additional questions" in last and "Aadhaar number" in last
    assert "XXXX" in last and "234567890124" not in last
    # published forms are frozen
    c.post(f"{base}/publish")
    assert c.post(f"{base}/fields", json={"label": {"en": "Late"}}).status_code == 422


def test_supervisor_sets_the_printed_language(sup_client):  # noqa: F811
    c = sup_client
    d = c.post("/api/forms", content=fillable_pdf(), headers={"X-Filename": "ration.pdf"}).json()
    assert d["source_lang"] == "en"
    base = f"/api/forms/{d['form_id']}/versions/{d['version']}"
    r = c.patch(base, json={"source_lang": "hi"})
    assert r.status_code == 200 and r.json()["deva_lang"] == "hi"
    assert c.patch(base, json={"source_lang": "fr"}).status_code == 422
