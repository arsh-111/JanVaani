"""The questionnaire and the fill coordinates come from the official CBAC PDF (PyMuPDF), and that same PDF is filled."""
import copy
import hashlib
import json

import pytest

pymupdf = pytest.importorskip("pymupdf")

from app.forms import BUNDLED_DIR, load_form, load_layout, reload_form  # noqa: E402
from app.pdfform.analyze import analyze  # noqa: E402
from app.pdfform.build import build, load_lexicon, parse_band  # noqa: E402
from app.pdfform.store import bundled_pdf  # noqa: E402

from .conftest import full_female_answers  # noqa: E402

OFFICIAL = bundled_pdf()


@pytest.fixture(scope="module")
def analysis():
    return analyze(OFFICIAL.read_bytes())


# ------------------------------------------------------------------ reading the PDF
def test_reads_questionnaire_from_pdf(analysis):
    assert analysis["page_count"] == 4
    roles = [p["role"] for p in analysis["pages"]]
    assert roles[0].startswith("scanned") and roles[1].startswith("scanned")  # covering letter: image only
    assert roles[2].startswith("form") and roles[3].startswith("form")
    kinds = [i["kind"] for i in analysis["items"]]
    assert kinds.count("text") == 13 and kinds.count("scored") == 6 and kinds.count("yesno") == 23
    assert kinds.count("circle") == 2 and kinds.count("total") == 1
    assert "Community Based Assessment Checklist" in analysis["title"]
    titles = [s["title"] for s in analysis["sections"]]
    assert "B2: Women only" in titles and "Part A: Risk Assessment" in titles


def test_geometry_is_exact(analysis):
    by = {i["label"]: i for i in analysis["items"]}
    tob = next(i for i in analysis["items"] if i["label"].startswith("2. Do you smoke"))
    assert [o["score"] for o in tob["options"]] == [0, 1, 2]
    # each oval target is the printed digit itself, inside the "Circle Any" cell of its row
    for o in tob["options"]:
        d, c = o["digit_rect"], o["circle_cell"]
        assert c[0] <= d[0] < d[2] <= c[2] and c[1] <= d[1] < d[3] <= c[3]
    doc = pymupdf.open(OFFICIAL)
    assert doc[2].get_textbox(pymupdf.Rect(tob["options"][2]["digit_rect"])).strip() == "2"
    fuel = next(i for i in analysis["items"] if i["kind"] == "circle" and "Fuel" in i["label"])
    assert [o["text"] for o in fuel["options"]] == ["Firewood", "Crop Residue", "Cow dung cake", "Coal", "Kerosene"]
    exact = doc[3].search_for("Coal")[0]  # character-exact (stored to 0.01 pt)
    assert all(abs(a - b) < 0.01 for a, b in zip(fuel["options"][3]["rects"][0], exact))
    assert by["State Health Insurance Schemes: (Y/N)"]["codes"] == ["Y", "N"]
    waist = next(i for i in analysis["items"] if "waist" in i["label"])
    assert waist["sub_columns"] == ["Female", "Male"]


# ------------------------------------------------------------------ building the form from it
def test_form_comes_from_pdf(analysis):
    form, layout, report = build(analysis)
    ids = [f["id"] for f in form["fields"]]
    assert len(ids) == 44 and not report["generated"] and not report["unused_lexicon"]
    by = {f["id"]: f for f in form["fields"]}
    # wording, scores, bands and rules are the PDF's
    assert by["b1_fever_2wk"]["label"]["en"] == "Fever for > 2 weeks*"
    assert {o["value"]: o["score"] for o in by["a6_family_history"]["options"]} == {"Y": 2, "N": 0}
    assert {o["value"]: o["score"] for o in by["a2_tobacco"]["options"]} == {"never": 0, "past_or_sometimes": 1, "daily": 2}
    assert [(b["min"], b["max"], b["score"]) for b in by["a1_age"]["bands"] if b.get("on_pdf", True)] == \
        [(30, 39, 0), (40, 49, 1), (50, 999, 2)]
    assert by["a4_waist"]["bands_by"]["field"] == "sex"  # bands chosen by another answer (generic rule)
    assert [b["max"] for b in by["a4_waist"]["bands_by"]["bands"]["F"]] == [80, 90, 999]
    assert [b["max"] for b in by["a4_waist"]["bands_by"]["bands"]["M"]] == [90, 100, 999]
    assert form["scoring"]["high_risk_above"] == 4
    assert by["b1_cough_2wk"]["flags"] == ["tb_star"] and by["b1_family_tb"]["flags"] == ["tb_dstar"]
    assert by["b1_fits"]["flags"] == []
    assert all(by[i]["applies_if"] == {"field": "sex", "equals": "F"} for i in ids if i.startswith("b2_"))
    # spoken prompts in all three languages come along from the lexicon
    assert all(by["a3_alcohol"]["prompts"][lang] for lang in ("mr", "hi", "en"))
    # options the paper form does not print stay answerable but are never circled
    fuel = {o["value"]: o for o in by["c_cooking_fuel"]["options"]}
    assert fuel["lpg"]["on_pdf"] is False and "lpg" not in layout["c_cooking_fuel"]["options"]
    assert set(layout) >= set(ids) | {"_total"}


def test_a_different_pdf_gives_a_different_questionnaire(analysis):
    """Questions are not hard-coded: edit what the PDF says and the form follows."""
    a = copy.deepcopy(analysis)
    items = a["items"]
    fam = next(i for i in items if i["label"].startswith("6."))
    fam["options"][1]["score"] = 3  # the PDF now scores family history 'Yes' as 3
    items[:] = [i for i in items if i["label"] != "History of fits"]  # a question removed from the PDF
    extra = copy.deepcopy(next(i for i in items if i["label"] == "Shortness of breath"))
    extra["label"] = "Chest pain on walking"  # a question the lexicon has never seen
    items.append(extra)
    note = next(n for n in a["notes"] if "score above" in n["text"])
    note["text"] = note["text"].replace("above 4", "above 5")

    def fake_translate(text, lang):
        return f"[{lang}] {text}"

    form, layout, report = build(a, translate=fake_translate)
    by = {f["id"]: f for f in form["fields"]}
    assert "b1_fits" not in by
    assert {o["value"]: o["score"] for o in by["a6_family_history"]["options"]}["Y"] == 3
    assert form["scoring"]["high_risk_above"] == 5
    gen = [f for f in form["fields"] if f.get("generated")]
    assert len(gen) == 1 and gen[0]["type"] == "yesno" and gen[0]["section"] == "B1"
    assert gen[0]["prompts"]["en"] == "Do you have chest pain on walking?"
    assert gen[0]["prompts"]["mr"] == "[mr] Do you have chest pain on walking?"
    assert layout[gen[0]["id"]]["rect"] == extra["value_rect"]


def test_parse_band():
    assert parse_band("30-39 years") == {"min": 30, "max": 39}
    assert parse_band("≥ 50 years") == {"min": 50, "max": 999}
    assert parse_band("80 cm or less") == {"min": 0, "max": 80}
    assert parse_band("More than 100 cm") == {"min": 101, "max": 999}


def test_lexicon_is_not_the_questionnaire():
    lex = load_lexicon()
    assert "Translation memory" in lex["_about"]
    assert load_form()["version"].startswith("pdf-")


# ------------------------------------------------------------------ filling the official PDF
def _words_in(page, rect):
    """Words whose centre lies in the box, minus what the blank form already prints there."""
    r = pymupdf.Rect(rect)
    return " ".join(w[4] for w in page.get_text("words") if r.contains(pymupdf.Point((w[0] + w[2]) / 2, (w[1] + w[3]) / 2))
                    and not set(w[4]) <= {"_"})


def _ovals(page):
    """Centres of the ellipses JanVaani drew (stroked paths made of curves)."""
    out = []
    for d in page.get_drawings():
        if any(it[0] == "c" for it in d["items"]):
            r = d["rect"]
            out.append(((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2, r))
    return out


def test_fills_the_official_pdf_in_place():
    from app.pdfform.fill import render_record

    before = hashlib.sha256((BUNDLED_DIR / "template.pdf").read_bytes()).hexdigest()
    ans = full_female_answers(name="रमेश पाटील", a2_tobacco="daily", a4_waist=92, a6_family_history="Y",
                              b1_cough_2wk="Y", c_cooking_fuel=["firewood", "coal"], identifier="123456789012")
    doc = pymupdf.open(stream=render_record(ans, {"record_id": "T1"}), filetype="pdf")
    tpl = pymupdf.open(BUNDLED_DIR / "template.pdf")
    lay = load_layout()
    assert doc.page_count == tpl.page_count == 4
    assert hashlib.sha256((BUNDLED_DIR / "template.pdf").read_bytes()).hexdigest() == before  # source untouched
    p2, p3 = doc[2], doc[3]
    # page text of the original form is all still there, untouched
    assert tpl[3].get_text("text").split("\n")[0] in p3.get_text("text")
    # answers sit in the boxes measured from the PDF
    assert "रमेश" in p2.get_text("text", clip=pymupdf.Rect(lay["name"]["rect"]))
    assert _words_in(p2, lay["telephone"]["rect"]) == "9876543210"
    assert _words_in(p2, lay["health_insurance_scheme"]["rect"]) == "Y"
    assert _words_in(p2, lay["date"]["rect"]) == "27/11/2026"
    assert _words_in(p2, lay["identifier"]["rect"]) == "XXXX 9012"  # masked
    assert _words_in(p3, lay["b1_cough_2wk"]["rect"]) == "Yes"
    assert _words_in(p3, lay["b1_fits"]["rect"]) == "No"
    # circles: centred on the right printed score digit / option word
    ovals2, ovals3 = _ovals(p2), _ovals(p3)

    def circled(ovals, rect):
        cx, cy = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
        return any(abs(ox - cx) < 1.0 and abs(oy - cy) < 2.0 and r.contains(pymupdf.Point(cx, cy)) for ox, oy, r in ovals)

    rows = {r["key"]: r["oval"] for r in lay["a2_tobacco"]["rows"]}
    assert circled(ovals2, rows["daily"]) and not circled(ovals2, rows["never"])
    waist = lay["a4_waist"]["rows"]
    assert circled(ovals2, waist[2]["oval"]) and not circled(ovals2, waist[1]["oval"])  # 92 cm, female -> 2
    assert circled(ovals3, lay["c_cooking_fuel"]["options"]["firewood"][0])
    assert circled(ovals3, lay["c_cooking_fuel"]["options"]["coal"][0])
    assert not circled(ovals3, lay["c_cooking_fuel"]["options"]["kerosene"][0])
    # write score + total (52y=2, daily=2, alcohol N=0, 92cm F=2, activity ge150=0, family Y=2 -> 8)
    assert _words_in(p2, lay["a2_tobacco"]["score_rect"]) == "2"
    assert _words_in(p2, lay["_total"]["rect"]) == "8"
    assert "92 cm" in p2.get_text("text", clip=pymupdf.Rect(lay["a4_waist"]["note_rect"]))


def test_unprinted_circle_options_are_written_and_ringed():
    """LPG (fuel) and 'none' (exposure) are not printed on the CBAC: the answer is written after the line and ringed."""
    from app.pdfform.fill import free_after_options, render_record

    lay = load_layout()
    doc = pymupdf.open(stream=render_record({"c_cooking_fuel": ["lpg"], "c_occupational": ["none"]}, {"id": "t"}), filetype="pdf")
    p3 = doc[3]
    tpl3 = pymupdf.open(BUNDLED_DIR / "template.pdf")[3]
    for fid, word in (("c_cooking_fuel", "LPG"), ("c_occupational", "None")):
        area = free_after_options(tpl3, lay[fid])
        assert area is not None and area.x0 > max(r[2] for rs in lay[fid]["options"].values() for r in rs if r[1] >= area.y0 - 1)
        assert word in p3.get_text("text", clip=area)
        ink = [w for w in p3.get_text("words", clip=area)]
        cx = (min(w[0] for w in ink) + max(w[2] for w in ink)) / 2
        cy = (min(w[1] for w in ink) + max(w[3] for w in ink)) / 2
        assert any(abs(ox - cx) < 3 and r.contains(pymupdf.Point(cx, cy)) for ox, oy, r in _ovals(p3)), fid
    # nothing printed got ringed
    for fid in ("c_cooking_fuel", "c_occupational"):
        for rs in lay[fid]["options"].values():
            c = pymupdf.Point((rs[0][0] + rs[0][2]) / 2, (rs[0][1] + rs[0][3]) / 2)
            assert not any(r.contains(c) for _, _, r in _ovals(p3))


def test_debug_pdfs_render():
    from app.pdfform import debug

    for data in (debug.grid(), debug.overlay()):
        assert pymupdf.open(stream=data, filetype="pdf").page_count == 4


# ------------------------------------------------------------------ uploading a PDF in the app
@pytest.fixture()
def client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import config

    monkeypatch.setattr(config.settings, "database_url", f"sqlite:///{tmp_path / 'up.db'}")
    monkeypatch.setenv("FORM_STORE", str(tmp_path / "forms"))
    reload_form()
    from app.main import app

    with TestClient(app) as c:
        yield c
    monkeypatch.undo()
    reload_form()


def _token(client, user, pw):
    return client.post("/api/auth/login", json={"username": user, "password": pw}).json()["token"]


def test_upload_official_pdf(client, tmp_path):
    sup = {"Authorization": f"Bearer {_token(client, 'supervisor', 'super123')}"}
    asha = {"Authorization": f"Bearer {_token(client, 'asha', 'asha123')}"}
    pdf = OFFICIAL.read_bytes()
    assert client.post("/api/forms/official", content=pdf, headers=asha).status_code == 403
    assert client.post("/api/forms/official", content=b"hello", headers=sup).status_code == 422

    scanned = pymupdf.open()  # a scan without a text layer cannot be read: say so, do not guess
    page = scanned.new_page()
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), 0)
    pix.clear_with(200)
    page.insert_image(page.rect, pixmap=pix)
    r = client.post("/api/forms/official", content=scanned.tobytes(), headers=sup)
    assert r.status_code == 422 and "scanned" in r.json()["detail"]

    r = client.post("/api/forms/official", content=pdf, headers={**sup, "X-Filename": "cbac.pdf"})
    assert r.status_code == 200, r.text
    draft = r.json()  # an upload is a draft until the supervisor publishes it
    assert draft["draft"] is True and draft["summary"]["questions"] == 44 and draft["source"]["filename"] == "cbac.pdf"
    assert client.get("/api/forms/official", headers=asha).json()["uploaded"] is False  # interviews unchanged
    assert client.get("/api/forms/draft", headers=asha).status_code == 403
    r = client.post("/api/forms/draft/publish", headers=sup)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["uploaded"] is True and body["summary"]["questions"] == 44 and body["source"]["filename"] == "cbac.pdf"
    assert client.get("/api/forms/draft", headers=sup).status_code == 404
    assert (tmp_path / "forms" / "active" / "template.pdf").read_bytes() == pdf
    q = {x["id"]: x for x in body["questions"]}
    assert q["a6_family_history"]["page"] == 3 and q["b2_breast_lump"]["applies_if"]["equals"] == "F"
    info = client.get("/api/forms/official", headers=asha).json()
    assert info["version"] == body["version"]
    token = sup["Authorization"].split()[1]
    for kind in ("template", "sample", "overlay", "grid"):
        res = client.get(f"/api/forms/official/{kind}.pdf?token={token}")
        assert res.status_code == 200 and res.content[:4] == b"%PDF", kind
    assert client.get("/api/forms/official/sample.pdf").status_code == 401
    audit = client.get("/api/audit", headers=sup).json()
    assert any(a["action"] == "form_upload" for a in audit)
    assert client.delete("/api/forms/official", headers=sup).json()["uploaded"] is False


def test_layout_overrides_nudge_coordinates(tmp_path, monkeypatch):
    import shutil

    store = tmp_path / "forms" / "active"
    shutil.copytree(BUNDLED_DIR, store)
    (store / "overrides.json").write_text(json.dumps({"_shift": {"name": [2, 1]}, "phc": {"rect": [80, 159, 240, 171]}}))
    monkeypatch.setenv("FORM_STORE", str(tmp_path / "forms"))
    reload_form()
    try:
        base = json.loads((BUNDLED_DIR / "layout.json").read_text(encoding="utf-8"))
        lay = load_layout()
        assert lay["name"]["rect"] == [v + d for v, d in zip(base["name"]["rect"], [2, 1, 2, 1])]
        assert lay["phc"]["rect"] == [80, 159, 240, 171]
    finally:
        monkeypatch.undo()
        reload_form()
