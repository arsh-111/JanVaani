"""Where answers land on a table form the engine has never seen: in the answer cell (not after the question text),
options printed in cells are circled (a number circles the range it falls in: 3 -> "2-5"), and the table's own
furniture (column headings, serial numbers) is not asked as questions. Synthetic PDFs only, several shapes."""
import pytest

pymupdf = pytest.importorskip("pymupdf")

from app.forms import form_scope, load_form, reload_form  # noqa: E402
from app.pdfform.analyze import analyze  # noqa: E402
from app.pdfform.build import build, parse_band  # noqa: E402


def _cell(page, rect, text=None, bold=False, size=10):
    page.draw_rect(pymupdf.Rect(rect), color=(0, 0, 0), width=0.8)
    if text:
        page.insert_text((rect[0] + 6, (rect[1] + rect[3]) / 2 + 4), text, fontsize=size,
                         fontname="hebo" if bold else "helv")


def survey_pdf() -> bytes:
    """Sl. No. | Question | Answer, every answer cell blank (JanVaani writes each answer in)."""
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_text((180, 50), "INFORMATION FORM", fontsize=15)
    x = [40, 80, 300, 555]
    y = 90
    _cell(p, [40, y, 555, y + 22], "PART A: RESPONDENT DETAILS", bold=True)
    y += 22
    for a, b, t in zip(x, x[1:], ["Sl. No.", "Question", "Answer"]):
        _cell(p, [a, y, b, y + 20], t, bold=True, size=8)
    y += 20
    for no, q in [("1.", "Name"), ("2.", "Age (in years)"), ("3.", "Occupation"),
                  ("4.", "Number of family members"), ("5.", "Annual Household Income (in Rs.)")]:
        _cell(p, [x[0], y, x[1], y + 40], no)
        _cell(p, [x[1], y, x[2], y + 40], q)
        _cell(p, [x[2], y, x[3], y + 40])
        y += 40
    return doc.tobytes()


def mixed_pdf() -> bytes:
    """No headings, no serial numbers: label/answer pairs side by side, and word options in a row."""
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_text((50, 50), "Clinic Visit Slip", fontsize=15)
    y = 80
    _cell(p, [50, y, 130, y + 26], "Patient")
    _cell(p, [130, y, 330, y + 26])
    _cell(p, [330, y, 400, y + 26], "Age")
    _cell(p, [400, y, 545, y + 26])
    y += 26
    _cell(p, [50, y, 130, y + 26], "Gender")
    for i, o in enumerate(["Male", "Female", "Other"]):
        _cell(p, [130 + i * 138.33, y, 130 + (i + 1) * 138.33, y + 26], o)
    y += 26
    _cell(p, [50, y, 130, y + 26], "Visits this year")
    for i, o in enumerate(["0-1", "2-5", "More than 5"]):
        _cell(p, [130 + i * 138.33, y, 130 + (i + 1) * 138.33, y + 26], o)
    return doc.tobytes()


def _items(pdf: bytes) -> dict[str, dict]:
    return {it["label"]: it for it in analyze(pdf)["items"]}


# ------------------------------------------------------------------ reading
def test_only_real_questions_are_read():
    assert list(_items(survey_pdf())) == ["Name", "Age (in years)", "Occupation", "Number of family members",
                                          "Annual Household Income (in Rs.)"]


def test_serial_number_is_kept_as_the_question_number():
    assert [it.get("qno") for it in _items(survey_pdf()).values()] == ["1", "2", "3", "4", "5"]


def test_answer_place_is_the_answer_cell_not_after_the_question():
    items = _items(survey_pdf())
    for label in ("Name", "Age (in years)", "Occupation", "Number of family members",
                  "Annual Household Income (in Rs.)"):
        x0, _, x1, _ = items[label]["value_rect"]
        assert x0 >= 300 and 500 <= x1 <= 555, (label, items[label]["value_rect"])  # the whole cell, not trimmed


def test_option_cells_are_options_of_the_question():
    it = _items(mixed_pdf())["Visits this year"]
    assert it["kind"] == "options" and [o["text"] for o in it["options"]] == ["0-1", "2-5", "More than 5"]
    for o in it["options"]:
        assert o["rects"] and o["rects"][0][0] >= 130  # the printed option itself, in the answer column


def test_side_by_side_pairs_each_get_their_own_cell():
    items = _items(mixed_pdf())
    assert items["Patient"]["value_rect"][0] >= 130 and items["Patient"]["value_rect"][2] <= 330
    assert items["Age"]["value_rect"][0] >= 400
    assert [o["text"] for o in items["Gender"]["options"]] == ["Male", "Female", "Other"]
    assert "Male" not in items and "Female" not in items  # options are not questions


def test_filling_instructions_are_not_part_of_the_question():
    from app.pdfform.build import clean_label

    assert clean_label("Number of family members (circle any one)") == "Number of family members"
    assert clean_label("Gender (Tick one)") == "Gender" and clean_label("Age (in years)") == "Age (in years)"


def test_plus_means_or_more():
    assert parse_band("4+") == {"min": 4, "max": 999} and parse_band("10 +") == {"min": 10, "max": 999}


def test_number_options_become_a_number_with_ranges():
    form, layout, _ = build(analyze(mixed_pdf()))
    f = next(f for f in form["fields"] if f["label"]["en"] == "Visits this year")
    assert f["type"] in ("int", "number") and not f.get("scored") and "bands" not in f  # a plain number, no score
    assert [(r["min"], r["max"]) for r in layout[f["id"]]["ranges"]] == [(0, 1), (2, 5), (6, 999)]
    g = next(f for f in form["fields"] if f["label"]["en"] == "Gender")
    assert g["type"] == "choice" and [o["label"]["en"] for o in g["options"]] == ["Male", "Female", "Other"]


# ------------------------------------------------------------------ filling
def _render(pdf: bytes, tmp_path, answers_by_label: dict) -> pymupdf.Page:
    from app.pdfform.fill import render_record
    from app.pdfform.store import ingest

    ingest(pdf, "form.pdf", target=tmp_path / "v1")
    with form_scope(tmp_path / "v1"):
        reload_form()
        fields = {f["label"]["en"]: f for f in load_form()["fields"]}
        ans = {}
        for label, v in answers_by_label.items():
            f = fields[label]
            ans[f["id"]] = next((o["value"] for o in f.get("options", []) if o["label"]["en"] == v), v)
        out = pymupdf.open(stream=render_record(ans), filetype="pdf")
    reload_form()
    return out[0]


def _rings(page, template: bytes) -> list[pymupdf.Rect]:
    before = {tuple(round(v) for v in d["rect"]) for d in pymupdf.open(stream=template)[0].get_drawings()}
    return [d["rect"] for d in page.get_drawings() if tuple(round(v) for v in d["rect"]) not in before]


def _word_at(page, text: str, clip) -> bool:
    return any(w[4] == text for w in page.get_text("words", clip=pymupdf.Rect(clip)))


def test_filled_answers_sit_in_the_answer_cells(tmp_path):
    page = _render(survey_pdf(), tmp_path, {"Name": "Devi Salegaonkar", "Age (in years)": 32,
                                            "Occupation": "Businessman", "Number of family members": 5})
    assert _word_at(page, "Devi", [300, 132, 555, 172])     # Name row, answer column
    assert _word_at(page, "32", [300, 172, 555, 212])
    assert _word_at(page, "Businessman", [300, 212, 555, 252])
    assert _word_at(page, "5", [300, 252, 555, 292])        # family members: written in its blank cell too
    assert not _word_at(page, "Devi", [80, 132, 300, 172])  # never beside the question


def test_number_circles_the_range_it_falls_in(tmp_path):
    pdf = mixed_pdf()
    page = _render(pdf, tmp_path, {"Visits this year": 3})
    rings = _rings(page, pdf)
    band = next(w for w in page.get_text("words") if w[4] == "2-5")
    assert any(r.contains(pymupdf.Point((band[0] + band[2]) / 2, (band[1] + band[3]) / 2)) for r in rings)
    assert not _word_at(page, "3", [130, 106, 545, 132])  # circled, not written


def test_word_option_is_circled(tmp_path):
    pdf = mixed_pdf()
    page = _render(pdf, tmp_path, {"Gender": "Female", "Visits this year": 3})
    rings = _rings(page, pdf)
    for word in ("Female", "2-5"):
        w = next(x for x in page.get_text("words") if x[4] == word)
        assert any(r.contains(pymupdf.Point((w[0] + w[2]) / 2, (w[1] + w[3]) / 2)) for r in rings), word
