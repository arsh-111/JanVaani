"""Household schedules drawn as vector art (Census 2011 style): code lists, the per-person block, and filling."""
import copy
import json

import pymupdf

from app.forms import form_scope, groups, reload_form
from app.pdfform import roster
from app.pdfform.build import COUNT_FIELD, build

PITCH = 40.0


def test_code_lists_from_ocr_text():
    assert roster.codes_in("Male......1 Female .... 2 Other...3") == [
        {"code": "1", "text": "Male"}, {"code": "2", "text": "Female"}, {"code": "3", "text": "Other"}]
    assert [c["text"] for c in roster.codes_in("Yes-1/No-2")] == ["Yes", "No"]
    assert roster.codes_in("School......l College....2")[0] == {"code": "1", "text": "School"}  # OCR'd "l"
    assert roster.codes_in("see column 4 of section 2") == []  # a reference, not a list
    assert roster.code_list({1: "a", 3: "c", 4: "d"}) == [{"code": "1", "text": "a"}, {"code": "3", "text": "c"},
                                                          {"code": "4", "text": "d"}]  # one lost line tolerated
    assert [c["code"] for c in roster.code_list({1: "Bus", 2: "Train", 0: "No travel"})] == ["1", "2", "0"]


def _slot(label, qno, answer, place, codes=None, serial=False, page=0):
    return {"kind": "slot", "page": page, "label": label, "help": "", "qno": qno, "part": None, "answer": answer,
            "codes": codes or [], "place": place, "group": "member", "section": "Members", "confidence": 80,
            "needs_review": True, "serial": serial, "rows": {"pitch": PITCH, "count": 2}}


def analysis():
    """What roster.read_page returns for a two-row schedule (page 0) whose name column repeats on page 1."""
    name = _slot("Name of the person", 2, "text", {"kind": "text", "rect": [60, 100, 200, 120]})
    name["also"] = [{"place": {"kind": "text", "rect": [60, 60, 200, 80]}, "page": 1, "pitch": PITCH}]
    items = [
        {"kind": "slot", "page": 0, "label": "Village", "help": "", "qno": None, "part": None, "answer": "text",
         "codes": [], "place": {"kind": "text", "rect": [100, 40, 300, 55]}, "group": None, "section": "Household",
         "confidence": 90, "needs_review": True},
        _slot("Serial number", 1, "digits", {"kind": "comb", "rects": [[20, 100, 32, 112], [32, 100, 44, 112]]},
              serial=True),
        name,
        _slot("Sex", 3, "code", {"kind": "code", "rect": [210, 100, 225, 115], "text_rect": [228, 100, 290, 115]},
              codes=[{"code": "1", "text": "Male"}, {"code": "2", "text": "Female"}, {"code": "3", "text": "Other"}]),
        _slot("Date of birth", 4, "date", {"kind": "comb", "date": "DDMMYYYY",
                                           "rects": [[300 + 12 * i, 100, 312 + 12 * i, 112] for i in range(8)]}),
        _slot("Is the person married", 5, "code", {"kind": "code", "rect": [420, 100, 435, 115]},
              codes=[{"code": "1", "text": "Yes"}, {"code": "2", "text": "No"}]),
        _slot("Address", 6, "text", {"kind": "text", "rect": [440, 100, 560, 125],
                                     "lines": [[440, 100, 560, 112], [440, 113, 560, 125]]}),
    ]
    return {"sha256": "0" * 64, "page_count": 2, "title": "Household Schedule", "items": items, "notes": [],
            "sections": [{"title": "Household", "page": 0}, {"title": "Members", "page": 0}],
            "pages": [{"page": 0, "role": "form page"}, {"page": 1, "role": "form page"}],
            "groups": {"member": {"rows": 2}}, "ocr": {"pages": [0, 1]}}


def test_build_makes_one_template_per_column_and_a_household_size():
    form, layout, report = build(analysis())
    by = {f["id"]: f for f in form["fields"]}
    assert form["groups"] == [{"id": "member", "count_field": COUNT_FIELD, "max": 4, "rows": 2,
                               "title": groups.TITLE}]
    ids = [f["id"] for f in form["fields"]]
    assert ids.index(COUNT_FIELD) < min(i for i, f in enumerate(form["fields"]) if f.get("group") == "member")
    serial = next(f for f in form["fields"] if f.get("auto") == "member_index")
    assert serial["type"] == "auto" and serial["group"] == "member"
    sex = next(f for f in form["fields"] if f["label"]["en"] == "Sex")
    assert {o.get("code") for o in sex["options"]} >= {"1", "2"}
    married = next(f for f in form["fields"] if f["id"].startswith("q5"))
    assert married["type"] == "yesno" and {o["value"]: o["code"] for o in married["options"]} == {"Y": "1", "N": "2"}
    assert next(f for f in form["fields"] if f["id"].startswith("q4"))["type"] == "date"
    assert all(f.get("needs_review") for f in form["fields"] if f.get("group"))
    name_lay = layout[next(i for i in ids if i.startswith("q2"))]
    assert name_lay["kind"] == "rows" and len(name_lay["rows"]) == 2
    assert name_lay["rows"][1]["rect"][1] == 100 + PITCH and name_lay["rows"][1]["also"][0]["page"] == 1
    assert name_lay["rows"][1]["also"][0]["rect"][1] == 60 + PITCH
    assert report["summary"]["person_rows"] == 2 and by[COUNT_FIELD]["validation"]["max"] == 4


def test_members_expand_and_take_a_second_sheet():
    form, layout, _ = build(analysis())
    raw = copy.deepcopy(form)
    groups.expand(raw)
    name3 = next(f for f in raw["fields"] if f.get("member") == 3 and f["template"].startswith("q2"))
    assert name3["applies_if"] == {"field": COUNT_FIELD, "gte": 3}
    lay = groups.expand_layout(copy.deepcopy(layout), raw)
    assert lay[name3["id"]]["sheet"] == 1 and lay[name3["id"]]["rect"] == layout[name3["template"]]["rows"][0]["rect"]


def _template() -> bytes:
    doc = pymupdf.open()
    for _ in range(2):
        doc.new_page(width=600, height=400)
    return doc.tobytes()


def test_fill_writes_codes_digits_dates_and_copies(tmp_path):
    form, layout, _ = build(analysis())
    (tmp_path / "form.json").write_text(json.dumps(form), encoding="utf-8")
    (tmp_path / "layout.json").write_text(json.dumps(layout), encoding="utf-8")
    (tmp_path / "template.pdf").write_bytes(_template())
    ids = {f["label"]["en"]: f["id"] for f in form["fields"]}
    with form_scope(tmp_path):
        reload_form()
        from app.pdfform.fill import render_record

        ans = {COUNT_FIELD: 3, "p1_" + ids["Name of the person"]: "Asha Devi", "p1_" + ids["Sex"]: "F",
               "p1_" + ids["Date of birth"]: "1985-03-07", "p1_" + ids["Serial number"]: 1,
               "p2_" + ids["Is the person married"]: "Y", "p2_" + ids["Address"]: "House 12, Shivapur",
               "p3_" + ids["Name of the person"]: "Third Person"}
        sex = next(f for f in form["fields"] if f["label"]["en"] == "Sex")
        assert any(o["value"] == "F" for o in sex["options"]), "Sex reuses the lexicon's F/M/O values"
        doc = pymupdf.open(stream=render_record(ans))
    reload_form()
    assert doc.page_count == 4  # a third person -> a second copy of the two-page form
    p0, p1 = doc[0].get_text(), doc[1].get_text()
    assert "Asha Devi" in p0 and "Asha Devi" in p1  # name written again where page 2 repeats the column
    assert "2" in doc[0].get_text(clip=pymupdf.Rect(209, 99, 226, 116))  # Female -> code 2
    assert "Female" in doc[0].get_text(clip=pymupdf.Rect(227, 99, 291, 116))
    dob = "".join(doc[0].get_text(clip=pymupdf.Rect(299, 99, 397, 113)).split())
    assert dob == "07031985"
    assert "1" in doc[0].get_text(clip=pymupdf.Rect(419, 99 + PITCH, 436, 116 + PITCH))  # Yes -> 1, on row 2
    assert "House 12" in doc[0].get_text(clip=pymupdf.Rect(439, 99 + PITCH, 561, 113 + PITCH))
    assert "Shivapur" in doc[0].get_text(clip=pymupdf.Rect(439, 112 + PITCH, 561, 126 + PITCH))
    assert "Third Person" in doc[2].get_text() and "Third Person" in doc[3].get_text()


def test_interview_asks_each_person_and_fills_their_row(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import config
    from app.pdfform import analyze as analyze_mod
    from tests.conftest import login
    from tests.test_integration import read_until

    monkeypatch.setattr(config.settings, "database_url", f"sqlite:///{tmp_path / 'd.db'}")
    monkeypatch.setenv("FORM_STORE", str(tmp_path / "forms"))
    monkeypatch.setattr(analyze_mod, "analyze", lambda pdf: analysis())  # the OCR reader is covered above
    from app.main import app

    with TestClient(app) as c:
        c.headers.update(login(c))
        d = c.post("/api/forms", content=_template(), headers={"X-Filename": "schedule.pdf"}).json()
        r = c.post(f"/api/forms/{d['form_id']}/versions/{d['version']}/publish")
        assert r.status_code == 200, r.text
        h = login(c, "asha", "asha123")
        form = c.get(f"/api/form?form_id={d['form_id']}", headers=h).json()
        ids = {f["label"]["en"]: f["id"] for f in form["fields"] if f.get("member") in (None, 1)}
        name = ids["Name of the person"].split("_", 1)[1]
        started = c.post("/api/sessions", json={"lang": "en", "form_id": d["form_id"]}, headers=h).json()
        rid, token = started["record_id"], h["Authorization"].split()[1]
        seen: list[dict] = []
        with c.websocket_connect(f"/ws/session/{rid}?token={token}&lang=en&conv=en&mode=auto") as ws:
            read_until(ws, {"question"}, seen)
            for fid, said in [(COUNT_FIELD, "2"), (f"p1_{name}", "Kavita Pawar"), (f"p2_{name}", "Ramesh Pawar")]:
                ws.send_text(json.dumps({"type": "goto", "field_id": fid}))
                q = read_until(ws, {"question"}, seen)
                while q["field_id"] != fid:  # the auto-advance to the next question may arrive first
                    q = read_until(ws, {"question"}, seen)
                ws.send_text(json.dumps({"type": "utterance", "text": said}))
                ev = read_until(ws, {"answer_extracted", "validation_failed"}, seen)
                assert ev["type"] == "answer_extracted", ev
            ws.send_text(json.dumps({"type": "finish", "force": True}))
            done = read_until(ws, {"done"}, seen)
        ans = done["answers"]
        assert ans[f"p1_{name}"] == "Kavita Pawar" and ans[f"p2_{name}"] == "Ramesh Pawar"
        serial = ids["Serial number"].split("_", 1)[1]
        assert ans[f"p1_{serial}"] == 1 and ans[f"p2_{serial}"] == 2 and f"p3_{serial}" not in ans
        pdf = pymupdf.open(stream=c.get(f"/api/records/{rid}/pdf?token={token}").content)
        assert pdf.page_count == 2 and "Ramesh Pawar" in pdf[0].get_text(clip=pymupdf.Rect(59, 99 + PITCH, 201, 121 + PITCH))


def test_spoken_dates_with_month_names():
    from app.extraction import _date

    assert _date("7 March 1983").value == "1983-03-07"
    assert _date("born on the 21st of September, 1990").value == "1990-09-21"
    assert _date("March 7, 1983").value == "1983-03-07"
    assert _date("७ मार्च १९८३").value == "1983-03-07"
    assert _date("जन्म 15 ऑगस्ट 1975 ला झाला").value == "1975-08-15"
    assert _date("12/03/2001").value == "2001-03-12"
    assert _date("in summer").status == "none"
