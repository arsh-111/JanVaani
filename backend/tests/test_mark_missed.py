"""The supervisor marks on the PDF what the reader missed (and fixes misplaced answer boxes); marked questions are
filled in place on the original form, not on an extra page."""
import pytest

pymupdf = pytest.importorskip("pymupdf")

from tests.conftest import login  # noqa: E402

from .test_form_agnostic import sup_client  # noqa: E402,F401  (fixture re-used)

MISSED_LABEL = "Blood group of the applicant"
MISSED_RECT = [50, 230, 250, 250]  # where the printed label sits
ANSWER_RECT = [260, 232, 520, 250]  # the blank beside it
OPTIONS_Y = 280


def table_with_a_missed_question() -> bytes:
    """A ruled table form (read fine), plus a question printed *outside* the table with no box or line: the reader
    does not pick it up. Also printed choice words for a question placed by hand."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 50), "Scholarship Application Form", fontsize=15)
    x0, x1, x2, y = 50, 250, 540, 80
    for label in ["Name of applicant", "Village", "Age", "Mobile number", "Name of school"]:
        page.draw_rect(pymupdf.Rect(x0, y, x1, y + 24), color=(0, 0, 0), width=0.8)
        page.draw_rect(pymupdf.Rect(x1, y, x2, y + 24), color=(0, 0, 0), width=0.8)
        page.insert_text((x0 + 4, y + 16), label, fontsize=10)
        y += 24
    page.insert_text((MISSED_RECT[0] + 2, MISSED_RECT[3] - 5), MISSED_LABEL, fontsize=10)
    page.insert_text((52, OPTIONS_Y), "Mode of travel:", fontsize=10)
    for x, word in [(150, "Bus"), (200, "Cycle"), (260, "Walk")]:
        page.insert_text((x, OPTIONS_Y), word, fontsize=10)
    return doc.tobytes()


def _upload(c) -> tuple[dict, str]:
    d = c.post("/api/forms", content=table_with_a_missed_question(), headers={"X-Filename": "scholarship.pdf"}).json()
    return d, f"/api/forms/{d['form_id']}/versions/{d['version']}"


def _sample(c, base) -> pymupdf.Document:
    token = c.headers["Authorization"].removeprefix("Bearer ")
    return pymupdf.open(stream=c.get(f"{base}/sample.pdf?token={token}").content, filetype="pdf")


def test_page_view_shows_found_boxes_and_possibly_missed_text(sup_client):  # noqa: F811
    c = sup_client
    d, base = _upload(c)
    assert MISSED_LABEL not in {q["label"] for q in d["questions"]}  # the reader really missed it
    v = c.get(f"{base}/pages").json()
    assert v["pages"][0]["width"] == 595 and v["pages"][0]["text_layer"]
    assert {b["label"] for b in v["boxes"]} >= {"Name of applicant", "Village", "Age"}
    assert all(b["movable"] for b in v["boxes"] if b["kind"] == "text")
    texts = [m["text"] for m in v["missed"]]
    assert any(MISSED_LABEL in t for t in texts)  # flagged as possibly missed
    assert not any("Name of applicant" in t for t in texts)  # questions that were read are not
    assert not any("Scholarship Application Form" == t for t in texts)  # nor the form's title
    png = c.get(f"{base}/pages/0.png?token={c.headers['Authorization'][7:]}")
    assert png.status_code == 200 and png.content[:4] == b"\x89PNG"
    asha = login(c, "asha", "asha123")["Authorization"][7:]
    assert c.get(f"{base}/pages/0.png?token={asha}").status_code == 403  # supervisors only
    assert c.get(f"{base}/pages/9.png?token={c.headers['Authorization'][7:]}").status_code == 404


def test_reads_the_words_inside_a_drawn_box(sup_client):  # noqa: F811
    c = sup_client
    _, base = _upload(c)
    r = c.post(f"{base}/pages/0/read", json={"rect": MISSED_RECT})
    assert r.status_code == 200 and r.json()["text"] == MISSED_LABEL
    assert c.post(f"{base}/pages/0/read", json={"rect": [0, 0, 1, 1]}).status_code == 422  # too small
    assert c.post(f"{base}/pages/0/read", json={"rect": [0, 0, 900, 900]}).status_code == 422  # off the page


def test_marked_question_is_filled_in_place_not_on_an_extra_page(sup_client):  # noqa: F811
    c = sup_client
    d, base = _upload(c)
    pages = len(_sample(c, base))
    r = c.post(f"{base}/fields", json={"label": {"en": MISSED_LABEL}, "type": "text",
                                       "place": {"page": 0, "rect": ANSWER_RECT, "label_rect": MISSED_RECT}})
    assert r.status_code == 200, r.text
    fid = r.json()["added_id"]
    box = next(b for b in c.get(f"{base}/pages").json()["boxes"] if b["field_id"] == fid)
    assert box["rect"] == ANSWER_RECT and box["label_rect"] == MISSED_RECT and box["added"]
    assert not any(MISSED_LABEL in m["text"] for m in c.get(f"{base}/pages").json()["missed"])  # now covered
    pdf = _sample(c, base)
    assert len(pdf) == pages  # no "Additional questions" page
    assert "Sample" in pdf[0].get_text("text", clip=pymupdf.Rect(ANSWER_RECT))  # written inside the drawn box
    # a box outside the page is refused, and nothing is added
    n = len(r.json()["questions"])
    bad = c.post(f"{base}/fields", json={"label": {"en": "Elsewhere"}, "place": {"page": 0, "rect": [500, 800, 700, 900]}})
    assert bad.status_code == 422 and len(c.get(base).json()["questions"]) == n
    # a question not printed at all still goes on the fallback page
    c.post(f"{base}/fields", json={"label": {"en": "Remarks of the supervisor"}})
    pdf = _sample(c, base)
    assert len(pdf) == pages + 1 and "Remarks of the supervisor" in pdf[-1].get_text()


def test_printed_options_are_circled(sup_client):  # noqa: F811
    c = sup_client
    _, base = _upload(c)
    rects = [[148, OPTIONS_Y - 10, 170, OPTIONS_Y + 3], [198, OPTIONS_Y - 10, 226, OPTIONS_Y + 3],
             [258, OPTIONS_Y - 10, 282, OPTIONS_Y + 3]]
    spec = {"label": {"en": "Mode of travel"}, "type": "choice",
            "options": [{"label": {"en": "Bus"}}, {"label": {"en": "Cycle"}}, {"label": {"en": "Walk"}}]}
    assert c.post(f"{base}/fields", json={**spec, "place": {"page": 0, "option_rects": rects[:2]}}).status_code == 422
    r = c.post(f"{base}/fields", json={**spec, "place": {"page": 0, "option_rects": rects}})
    assert r.status_code == 200, r.text
    page = _sample(c, base)[0]  # the sample answer is the first option: "Bus" gets a ring
    rings = [dr["rect"] for dr in page.get_drawings() if dr["rect"].intersects(pymupdf.Rect(rects[0]))]
    assert rings and not any(dr["rect"].intersects(pymupdf.Rect(rects[2])) for dr in page.get_drawings())


def test_misplaced_answer_box_can_be_moved(sup_client):  # noqa: F811
    c = sup_client
    _, base = _upload(c)
    box = next(b for b in c.get(f"{base}/pages").json()["boxes"] if b["label"] == "Village")
    new = [300, 400, 520, 420]
    r = c.put(f"{base}/fields/{box['field_id']}/place", json={"page": 0, "rect": new})
    assert r.status_code == 200, r.text
    moved = next(b for b in c.get(f"{base}/pages").json()["boxes"] if b["field_id"] == box["field_id"])
    assert moved["rect"] == new
    page = _sample(c, base)[0]
    assert page.get_text("text", clip=pymupdf.Rect(new)).strip()  # the village is written in the new place
    assert not page.get_text("text", clip=pymupdf.Rect(box["rect"])).strip()  # and no longer in the old one
    assert c.put(f"{base}/fields/{box['field_id']}/place", json={"page": 3, "rect": new}).status_code == 422
    assert "form_draft_place" in {a["action"] for a in c.get("/api/audit").json()}
    c.post(f"{base}/publish")  # published versions are frozen
    assert c.put(f"{base}/fields/{box['field_id']}/place", json={"page": 0, "rect": box["rect"]}).status_code == 422


def test_fixed_places_cannot_be_moved(sup_client):  # noqa: F811
    from .test_form_agnostic import fillable_pdf

    c = sup_client
    d = c.post("/api/forms", content=fillable_pdf(), headers={"X-Filename": "ration.pdf"}).json()
    base = f"/api/forms/{d['form_id']}/versions/{d['version']}"
    widget = next(b for b in c.get(f"{base}/pages").json()["boxes"] if b["kind"] == "widget")
    assert not widget["movable"]
    r = c.put(f"{base}/fields/{widget['field_id']}/place", json={"page": 0, "rect": [50, 50, 200, 70]})
    assert r.status_code == 422 and "fixed by the PDF" in r.json()["detail"]
