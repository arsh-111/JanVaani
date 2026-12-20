"""Read a form PDF with PyMuPDF and return its questionnaire *and* exact geometry.

Nothing here knows any form's questions in advance. Per page, in this order:
  1. fillable fields (AcroForm widgets: acroform.py) — the form's own fields, exact names and positions;
  2. ruled tables (`page.find_tables()`), cell texts and word boxes — table forms such as the CBAC;
  3. "Label: ______" lines on pages without tables (freeform.py);
  4. scanned pages: OCR when installed and the whole document is scanned (freeform.py), else reported, not guessed;
  5. pages whose letters are drawn as outlines (no text layer, no pictures, e.g. the Census household schedule):
     answer boxes, person rows and code lists from the drawings, words by OCR (roster.py).
The result is a list of items in reading order, each carrying the rectangles where an answer must go on the page:

  text      label cell + the free area to write in (after the label, or a "______" blank, or the empty cell next to it)
  scored    a question with a range of options; per option the score digit to circle ("Circle Any") and the
            "Write Score" cell; optional sub-columns (e.g. Female/Male bands for waist)
  total     the "Total Score" cell
  yesno     a symptom label and its empty "Yes/No" answer cell
  circle    "Circle all that apply" lines: a label and the option words to circle

  choice    a fillable radio group / combo box: its options and what to set for each
plus notes (footnotes, the risk threshold sentence).
All coordinates are PDF points in PyMuPDF's top-left origin space.
"""
from __future__ import annotations

import hashlib
import re
from typing import Any

import pymupdf

from . import roster
from .acroform import read_widgets
from .freeform import label_lines, ocr_available, ocr_textpage, ruled_cells

R = lambda r: [round(float(v), 2) for v in r]  # noqa: E731  JSON-friendly rect


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace(" ", " ")).strip()


class _Page:
    def __init__(self, page: pymupdf.Page, textpage: pymupdf.TextPage | None = None):
        self.page = page
        self.words = page.get_text("words", textpage=textpage)  # x0, y0, x1, y1, word, block, line, wno

    def words_in(self, rect) -> list[tuple]:
        r = pymupdf.Rect(rect)
        out = []
        for w in self.words:
            cx, cy = (w[0] + w[2]) / 2, (w[1] + w[3]) / 2
            if r.x0 <= cx <= r.x1 and r.y0 <= cy <= r.y1:
                out.append(w)
        return sorted(out, key=lambda w: (round(w[3], 0), w[0]))

    def text_in(self, rect) -> str:
        return _clean(" ".join(w[4] for w in self.words_in(rect)))

    def text_box(self, rect) -> list[float] | None:
        ws = self.words_in(rect)
        if not ws:
            return None
        return [min(w[0] for w in ws), min(w[1] for w in ws), max(w[2] for w in ws), max(w[3] for w in ws)]

    def snap(self, rect: list[float]) -> list[float]:
        """find_tables trims cells to their text when a column is blank: grow the cell out to the ruling around it."""
        if not hasattr(self, "_rules"):
            v, h = [], []
            for d in self.page.get_drawings():
                for it in d["items"]:
                    if it[0] == "l":
                        (a, b) = it[1], it[2]
                        if abs(a.x - b.x) < 1:
                            v.append((a.x, min(a.y, b.y), max(a.y, b.y)))
                        elif abs(a.y - b.y) < 1:
                            h.append((a.y, min(a.x, b.x), max(a.x, b.x)))
                    elif it[0] == "re":
                        r = it[1]
                        v += [(r.x0, r.y0, r.y1), (r.x1, r.y0, r.y1)]
                        h += [(r.y0, r.x0, r.x1), (r.y1, r.x0, r.x1)]
            self._rules = (v, h)
        v, h = self._rules
        x0, y0, x1, y1 = rect
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        across_y = [x for x, a, b in v if a - 1 <= cy <= b + 1]
        across_x = [y for y, a, b in h if a - 1 <= cx <= b + 1]
        return [max((x for x in across_y if x <= x0 + 1), default=x0), max((y for y in across_x if y <= y0 + 1), default=y0),
                min((x for x in across_y if x >= x1 - 1), default=x1), min((y for y in across_x if y >= y1 - 1), default=y1)]

    def find(self, needle: str, clip) -> list[list[float]]:
        """Exact character-level rectangles of a phrase (one per line it spans)."""
        return [R(q.rect) for q in self.page.search_for(needle, clip=pymupdf.Rect(clip), quads=True)]


def _rows(pg: _Page, table) -> list[list[dict[str, Any]]]:
    rows = []
    for row in table.rows:
        cells = []
        for c in row.cells:
            if c is None:
                continue
            rect = [float(v) for v in c]
            if rect[2] - rect[0] < 8:  # hairline spacer columns some generators add at the table edges
                continue
            rect = pg.snap(rect)
            if cells and [round(v) for v in cells[-1]["rect"]] == [round(v) for v in rect]:
                continue  # a merged cell find_tables split in two: the same ruled box once
            cells.append({"rect": rect, "text": pg.text_in(rect)})
        rows.append(cells)
    return rows


def _width(r) -> float:
    return r[2] - r[0]


def _value_area(pg: _Page, cell: dict[str, Any], right: dict[str, Any] | None) -> list[float]:
    """Free space in a label cell: from just after the label text to the cell edge (or through an empty neighbour)."""
    x0, y0, x1, y1 = cell["rect"]
    tb = pg.text_box(cell["rect"])
    start = (tb[2] + 6) if tb else x0 + 3
    end = (right["rect"][2] if right is not None and not right["text"] else x1) - 3
    if end - start < 18:  # label fills the cell: nothing sensible to write into
        start = max(x0 + 3, end - 18)
    return R([start, y0 + 0.8, end, y1 - 0.8])


def _section(text: str) -> dict[str, Any]:
    return {"title": text}


# ------------------------------------------------------------------ table kinds
# Table furniture, recognised by shape and common wording, never by a particular form:
#   a column-heading row ("Sl. No. | Question | Answer", "Particulars | Details") is not a question;
#   a serial-number cell ("1.", "2)", "(iv)", "a.") before a question is its number, not a question.
_SERIAL = re.compile(r"^\(?(\d{1,3}|[ivxlc]{1,6}|[a-z])[.):]?\)?$", re.I)
_HEADINGS = {"sl", "sl no", "s no", "sr no", "sno", "no", "serial", "serial no", "sr", "item", "items", "question",
             "questions", "particular", "particulars", "description", "details", "detail", "field", "fields",
             "answer", "answers", "response", "responses", "reply", "value", "values", "remarks", "information",
             "info", "options", "option", "query", "queries", "entry", "entries"}


def _heading_word(text: str) -> bool:
    return " ".join(re.sub(r"[^a-z]+", " ", text.lower()).split()) in _HEADINGS  # "Sl. No." -> "sl no"


def _heading_row(cells: list[dict[str, Any]]) -> bool:
    full = [c for c in cells if c["text"]]
    return len(full) >= 2 and all(_heading_word(c["text"]) for c in full)


def _short(cell: dict[str, Any]) -> bool:
    """Could be a printed option: a few words, not a label waiting for an answer ("Name:")."""
    t = cell["text"]
    return bool(t) and len(t) <= 24 and len(t.split()) <= 4 and not t.rstrip().endswith(":")


def _pad(rect, dx: float = 4) -> list[float]:
    return R([rect[0] + dx, rect[1] + 0.8, rect[2] - dx, rect[3] - 0.8])


def _kv_table(pg: _Page, pno: int, rows, twidth: float, items: list, sections: list) -> None:
    for cells in rows:
        if len(cells) == 1 and cells[0]["text"] and _width(cells[0]["rect"]) > 0.8 * twidth:
            sections.append({"title": cells[0]["text"], "page": pno, "rect": R(cells[0]["rect"])})
            continue
        if _heading_row(cells):
            continue
        n, i, qno = len(cells), 0, None
        while i < n:
            cell = cells[i]
            if not cell["text"]:
                i += 1
                continue
            nxt = cells[i + 1] if i + 1 < n else None
            m = _SERIAL.match(cell["text"])
            if m and nxt is not None and nxt["text"] and not _SERIAL.match(nxt["text"]):
                qno, i = m.group(1), i + 1  # "1." in its own column: the number of the question beside it
                continue
            # what follows the question in its row: empty cells (where the answer is written), or printed options
            j = i + 1
            while j < n and not cells[j]["text"]:
                j += 1
            empties = cells[i + 1:j]
            opts: list[dict[str, Any]] = []
            if not empties:
                k = i + 1
                while k < n and _short(cells[k]) and not (k + 1 < n and not cells[k + 1]["text"]):
                    opts.append(cells[k])  # a cell followed by an empty one is the label of the next pair
                    k += 1
                if len(opts) < 2:
                    opts = []
            item = _kv_item(pg, pno, cells, i, empties, opts, sections)
            if qno:
                item["qno"], qno = qno, None
            items.append(item)
            i = j if empties else i + 1 + len(opts)


def _kv_item(pg: _Page, pno: int, cells, i: int, empties, opts, sections: list) -> dict[str, Any]:
    cell = cells[i]
    label, rect = cell["text"], cell["rect"]
    item: dict[str, Any] = {"kind": "text", "page": pno, "label": label, "cell": R(rect),
                            "section": sections[-1]["title"] if sections else ""}
    if opts:  # "2 | 3 | 4+", "Male | Female | Other": the printed option words get circled
        item["kind"] = "options"
        item["options"] = [{"text": c["text"], "rects": [R(pg.text_box(c["rect"]) or c["rect"])],
                            "cell": R(c["rect"])} for c in opts]
        return item
    blank = re.search(r"_{3,}", label)
    if blank:  # "State Health Insurance Schemes: (Y/N) ________" -> write on the blank
        bw = [w for w in pg.words_in(rect) if re.fullmatch(r"_{3,}", w[4])]
        if bw:
            w = bw[0]
            item["value_rect"] = R([w[0], rect[1] + 0.8, w[2], rect[3] - 0.8])
        item["label"] = _clean(label[:blank.start()])
        m = re.search(r"\(([^)/]*/[^)]*)\)\s*$", item["label"])
        if m:  # "(Y/N)" -> the answer is written as one of these codes
            item["codes"] = [c.strip() for c in m.group(1).split("/")]
    if "value_rect" not in item:
        if empties:  # the empty cell(s) beside the question are where the answer is written
            item["value_rect"] = _pad([empties[0]["rect"][0], rect[1], empties[-1]["rect"][2], rect[3]])
        else:  # no answer cell: the free space after the label inside its own cell
            item["value_rect"] = _value_area(pg, cell, None)
    paren = re.search(r"\(([^)][^),]*,[^)]+)\)", item["label"])
    if paren and not item.get("codes"):  # "(Aadhar Card, UID, Voter ID)" -> one of these gets circled
        inline = []
        for o in (p.strip() for p in paren.group(1).split(",")):
            hits = pg.find(o, rect)
            if hits:
                inline.append({"text": o, "rects": hits})
        if inline:
            item["inline_options"] = inline
    return item


def _scored_table(pg: _Page, pno: int, rows, twidth: float, items: list, sections: list, notes: list) -> None:
    cols: dict[str, list[float]] = {}
    current: dict[str, Any] | None = None
    sub: list[tuple[str, float, float]] = []
    for cells in rows:
        texts = [c["text"].lower() for c in cells]
        if any("circle" in t for t in texts) and any("score" in t for t in texts):  # column header row
            for c in cells:
                t = c["text"].lower()
                key = ("question" if "question" in t else "range" if "range" in t else
                       "circle" if "circle" in t else "score" if "score" in t else None)
                if key:
                    cols[key] = c["rect"]
            continue
        if not cols:
            if cells and cells[0]["text"]:
                sections.append({"title": cells[0]["text"], "page": pno, "rect": R(cells[0]["rect"])})
            continue

        def col_of(c):
            cx = (c["rect"][0] + c["rect"][2]) / 2
            return next((k for k, r in cols.items() if r[0] - 1 <= cx <= r[2] + 1), None)

        first = cells[0] if cells else None
        if first and first["text"].lower().startswith("total"):
            score = next((c for c in cells if col_of(c) == "score"), None)
            if score:
                items.append({"kind": "total", "page": pno, "label": first["text"], "rect": R(score["rect"])})
            continue
        if first and first["text"] and _width(first["rect"]) > 0.8 * twidth:  # note spanning the table
            notes.append({"text": first["text"], "page": pno, "rect": R(first["rect"])})
            continue
        q = next((c for c in cells if col_of(c) == "question" and c["text"]), None)
        if q:
            current = {"kind": "scored", "page": pno, "label": q["text"], "cell": R(q["rect"]),
                       "section": sections[-1]["title"] if sections else "", "options": [], "sub_columns": []}
            score = next((c for c in cells if col_of(c) == "score"), None)
            current["score_rect"] = R(score["rect"]) if score else None
            qb = pg.text_box(q["rect"])  # free space under the question text (e.g. to note the waist in cm)
            current["note_rect"] = R([q["rect"][0] + 3, (qb[3] if qb else q["rect"][1]) + 1, q["rect"][2] - 3,
                                      q["rect"][3] - 1])
            sub = []
            items.append(current)
        if current is None:
            continue
        rng = [c for c in cells if col_of(c) == "range"]
        circ = next((c for c in cells if col_of(c) == "circle"), None)
        if circ is None:
            continue
        digit = re.fullmatch(r"-?\d+", circ["text"])
        if not digit:  # a sub-header row inside the range column ("Female | Male")
            if len(rng) > 1 and all(c["text"] for c in rng):
                sub = [(c["text"], c["rect"][0], c["rect"][2]) for c in rng]
                current["sub_columns"] = [s[0] for s in sub]
            continue
        dw = [w for w in pg.words_in(circ["rect"]) if re.fullmatch(r"-?\d+", w[4])]
        opt: dict[str, Any] = {"score": int(digit.group()), "circle_cell": R(circ["rect"]),
                               "digit_rect": R(dw[0][:4]) if dw else R(circ["rect"])}
        if sub and len(rng) == len(sub):
            opt["text"] = {name: c["text"] for (name, _, _), c in zip(sub, rng)}
            opt["text_rects"] = {name: R(c["rect"]) for (name, _, _), c in zip(sub, rng)}
        else:
            opt["text"] = " ".join(c["text"] for c in rng)
            opt["text_rects"] = R(rng[0]["rect"]) if rng else None
        current["options"].append(opt)


def _yesno_table(pg: _Page, pno: int, rows, twidth: float, items: list, sections: list, notes: list) -> None:
    yes_cols: list[list[float]] = []
    block: list[list[dict]] = []  # rows of (label, answer) pairs of the current section, for column-major order

    def flush():
        for col in range(max((len(r) for r in block), default=0)):
            for r in block:
                if col < len(r):
                    items.append(r[col])
        block.clear()

    for cells in rows:
        texts = [c["text"] for c in cells]
        if any(re.fullmatch(r"yes\s*/\s*no", t, re.I) for t in texts):  # section header with Yes/No columns
            flush()
            yes_cols = [c["rect"] for c in cells if re.fullmatch(r"yes\s*/\s*no", c["text"], re.I)]
            title = next((t for t in texts if t and not re.fullmatch(r"yes\s*/\s*no", t, re.I)), "")
            sections.append({"title": title, "page": pno, "rect": R(cells[0]["rect"])})
            continue
        if not yes_cols:
            if cells and cells[0]["text"]:
                sections.append({"title": cells[0]["text"], "page": pno, "rect": R(cells[0]["rect"]), "part": True})
            continue
        if len(cells) == 1 or (cells and cells[0]["text"] and _width(cells[0]["rect"]) > 0.8 * twidth):
            flush()
            if cells[0]["text"]:
                notes.append({"text": cells[0]["text"], "page": pno, "rect": R(cells[0]["rect"])})
            continue
        pairs = []
        for i, c in enumerate(cells[:-1]):
            ans = cells[i + 1]
            under_yes = any(ans["rect"][0] <= (y[0] + y[2]) / 2 <= ans["rect"][2] for y in yes_cols)
            if c["text"] and not ans["text"] and under_yes:
                pairs.append({"kind": "yesno", "page": pno, "label": c["text"], "cell": R(c["rect"]),
                              "value_rect": R(ans["rect"]), "section": sections[-1]["title"] if sections else ""})
        block.append(pairs)
    flush()


# ------------------------------------------------------------------ untabled "circle all that apply" block
def _rules(page: pymupdf.Page, region) -> list[float]:
    """y of horizontal ruling lines inside a region (rows of a table the table finder missed)."""
    ys = []
    for d in page.get_drawings():
        for it in d["items"]:
            if it[0] == "l" and abs(it[1].y - it[2].y) < 0.6 and abs(it[1].x - it[2].x) > 100:
                ys.append(it[1].y)
            elif it[0] == "re" and it[1].height < 1.5 and it[1].width > 100:
                ys.append((it[1].y0 + it[1].y1) / 2)
    ys = sorted(y for y in ys if region[1] - 2 <= y <= region[3] + 2)
    merged: list[float] = []
    for y in ys:
        if not merged or y - merged[-1] > 2:
            merged.append(y)
    return merged


def _split_label(text: str) -> tuple[str, str] | None:
    """Backtracking-free equivalent of matching ``^(.{3,80}?)\\s*[–—:-]\\s+(.*)$``; returns (group1, group2)."""
    size = len(text)
    if "\n" in text[:2]:
        return None
    for n in range(3, min(80, size) + 1):
        if text[n - 1] == "\n":  # '.' never matches a newline, so no longer label can match either
            return None
        j = n
        while j < size and text[j].isspace():
            j += 1
        if j >= size or text[j] not in "–—:-" or j + 1 >= size or not text[j + 1].isspace():
            continue
        e = j + 1
        while e < size and text[e].isspace():
            e += 1
        end = text.find("\n", e)
        if end == -1:
            return text[:n], text[e:]
        if end == size - 1:
            return text[:n], text[e:end]
    return None


def _circle_blocks(pg: _Page, pno: int, table_rects: list, items: list, sections: list, notes: list) -> None:
    page = pg.page
    lines = []
    for b in page.get_text("dict")["blocks"]:
        for ln in b.get("lines", []):
            r = pymupdf.Rect(ln["bbox"])
            if any(pymupdf.Rect(t).intersects(r) for t in table_rects):
                continue
            txt = _clean("".join(s["text"] for s in ln["spans"]))
            if txt:
                lines.append((r, txt))
    lines.sort(key=lambda x: (round(x[0].y0), x[0].x0))
    head = next((i for i, (_, t) in enumerate(lines) if re.search(r"circle\s+all", t, re.I)), None)
    if head is None:
        return
    hr, ht = lines[head]
    sections.append({"title": ht, "page": pno, "rect": R(hr)})
    body = lines[head + 1:]
    if not body:
        return
    region = [min(r.x0 for r, _ in body), hr.y1, max(r.x1 for r, _ in body), max(r.y1 for r, _ in body)]
    rules = _rules(page, [region[0], hr.y0, region[2], region[3] + 3])
    paras: list[list] = []
    for r, t in body:  # a new paragraph starts at each ruling line (or a clear vertical gap when there are none)
        if paras:
            prev = paras[-1][-1][0]
            crossed = any(prev.y1 - 1 <= y <= r.y0 + 1 for y in rules)
            gap = r.y0 - prev.y1 > 0.6 * r.height
            if not crossed and not gap:
                paras[-1].append((r, t))
                continue
        paras.append([(r, t)])
    for para in paras:
        text = _clean(" ".join(t for _, t in para))
        rect = pymupdf.Rect(para[0][0])
        for r, _ in para[1:]:
            rect |= r
        m = _split_label(text)
        if not m:
            notes.append({"text": text, "page": pno, "rect": R(rect)})
            continue
        label, rest = m[0].strip(), m[1]
        opts = []
        for o in (p.strip() for p in rest.split("/")):
            if not o:
                continue
            hits = []
            for frag in _fragments(pg, o, rect):
                hits.extend(frag)
            opts.append({"text": o, "rects": hits})
        items.append({"kind": "circle", "page": pno, "label": label, "cell": R(rect), "options": opts,
                      "section": ht})


def _fragments(pg: _Page, phrase: str, clip) -> list[list[list[float]]]:
    """Rectangles of a phrase that may wrap across lines: search it whole, else line by line."""
    hits = pg.find(phrase, clip)
    if hits:
        return [hits]
    words = phrase.split()
    out = []
    for cut in range(len(words) - 1, 0, -1):  # longest head that is on one line, then the tail
        a, b = " ".join(words[:cut]), " ".join(words[cut:])
        ha, hb = pg.find(a, clip), pg.find(b, clip)
        if ha and hb:
            return [ha[:1], hb[:1]]
    return out


# ------------------------------------------------------------------ entry point
def analyze(pdf: bytes | str) -> dict[str, Any]:
    data = pdf if isinstance(pdf, bytes) else open(pdf, "rb").read()
    doc = pymupdf.open(stream=data, filetype="pdf")
    items: list[dict[str, Any]] = []
    sections: list[dict[str, Any]] = []
    notes: list[dict[str, Any]] = []
    pages: list[dict[str, Any]] = []
    title = ""
    # OCR only when the whole document has no text layer (a fully scanned form). Scanned cover / instruction pages
    # in an otherwise digital form (e.g. the CBAC's first two pages) are skipped as before.
    fully_scanned = all(len(p.get_text().strip()) < 20 for p in doc)
    vector = [roster.is_vector_page(p) for p in doc]  # letters drawn as outlines: no text layer, no pictures
    ocr = {"needed": (fully_scanned and any(p.get_images() for p in doc)) or any(vector), "available": ocr_available(),
           "pages": []}
    groups: dict[str, Any] = {}
    for pno, page in enumerate(doc):
        info = {"page": pno, "size": R(page.rect)[2:], "text_chars": len(page.get_text().strip()),
                "images": len(page.get_images())}
        if vector[pno]:
            if not ocr["available"]:
                info["role"] = "drawn-letter page: no text layer, needs OCR to read"
                pages.append(info)
                continue
            got = roster.read_page(page, pno)
            ocr["pages"].append(pno)
            title = title or got["title"]
            items.extend(got["household"])
            items.extend(_merge_copies(items, got["members"]))
            if got.get("rows"):
                groups.setdefault("member", {"rows": got["rows"]["count"]})
            info["role"] = (f"form page (drawn letters, OCR): {len(got['household']) + len(got['members'])} answer places"
                            + (f", {got['rows']['count']} person rows" if got.get("rows") else ""))
            pages.append(info)
            continue
        textpage = None
        if info["text_chars"] < 20 and info["images"] and ocr["needed"]:
            textpage = ocr_textpage(page)
            if textpage is not None:
                ocr["pages"].append(pno)
        if info["text_chars"] < 20 and textpage is None:
            info["role"] = "scanned/image page: no text layer, no questions read" if info["images"] else "blank"
            pages.append(info)
            continue
        before = len(items)
        pg = _Page(page, textpage)
        if not title and pg.words:  # until a table heading says otherwise: the page's first line
            first = min(pg.words, key=lambda w: (w[1], w[0]))
            first_line = _clean(" ".join(w[4] for w in pg.words if (w[5], w[6]) == (first[5], first[6])))
        else:
            first_line = ""
        if page.first_widget is not None:  # fillable PDF: the form's own fields, exact names and positions
            items.extend(read_widgets(page, pno))
            title = title or first_line
            info["role"] = f"form page (fillable fields): {len(items) - before} answer places"
            pages.append(info)
            continue
        tabs = page.find_tables() if textpage is None else None
        if tabs is None or not tabs.tables:  # no tables found: blank ruled grid, else "Label: ______" lines
            found = ruled_cells(page, pg.words, pno) or label_lines(pg.words, page.rect.width, pno)
            items.extend(found)
            title = title or first_line
            info["role"] = (f"form page{' (OCR)' if textpage is not None else ''}: "
                            f"{len(items) - before} answer places")
            pages.append(info)
            continue
        table_rects = []
        for t in tabs.tables:
            rows = _rows(pg, t)
            table_rects.append(t.bbox)
            twidth = t.bbox[2] - t.bbox[0]
            flat = " ".join(c["text"].lower() for r in rows for c in r)
            if "circle" in flat and "score" in flat:
                _scored_table(pg, pno, rows, twidth, items, sections, notes)
            elif re.search(r"yes\s*/\s*no", flat):
                _yesno_table(pg, pno, rows, twidth, items, sections, notes)
            else:
                _kv_table(pg, pno, rows, twidth, items, sections)
        _circle_blocks(pg, pno, table_rects, items, sections, notes)
        if not title and tabs.tables:  # heading text above the first table
            top = min(t.bbox[1] for t in tabs.tables)
            title = pg.text_in([0, 0, page.rect.width, top])
        info["role"] = f"form page: {len(items) - before} answer places"
        pages.append(info)
    merged: list[dict[str, Any]] = []  # a sentence wrapped over two table rows is one note
    for n in notes:
        if merged and n["text"][:1].islower() and merged[-1]["page"] == n["page"]:
            merged[-1]["text"] += " " + n["text"]
            merged[-1]["rect"] = R(pymupdf.Rect(merged[-1]["rect"]) | pymupdf.Rect(n["rect"]))
        else:
            merged.append(dict(n))
    notes = merged
    if groups:
        sections[:0] = [{"title": t, "page": 0} for t in ("Household", "Members")
                        if any(it.get("section") == t for it in items)]
    return {"sha256": hashlib.sha256(data).hexdigest(), "page_count": doc.page_count, "pages": pages,
            "title": title, "sections": sections, "items": items, "notes": notes, "ocr": ocr, "groups": groups}


def _merge_copies(earlier: list[dict[str, Any]], found: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Columns a later page repeats ("Serial number", "Name of the person - copy from side A") are the same
    question written again: they become extra places for the earlier question, not new questions."""
    from .build import norm, similarity

    out = []
    for it in found:
        twin = next((e for e in earlier if e.get("group") == it.get("group") == "member" and e["page"] < it["page"]
                     and (not it.get("qno") or e.get("qno") == it.get("qno"))  # lead copies carry no number
                     and e.get("part", "") == it.get("part", "") and e.get("answer") == it.get("answer")
                     and norm(it["label"]) and (norm(it["label"]) in norm(e["label"])
                                                or similarity(it["label"], e["label"]) >= 0.75)), None)
        if twin is None:
            out.append(it)
        else:
            twin.setdefault("also", []).append({"place": it["place"], "page": it["page"], "pitch": it["rows"]["pitch"]})
    return out


if __name__ == "__main__":  # python -m app.pdfform.analyze form.pdf  -> dump what was read
    import json
    import sys

    print(json.dumps(analyze(sys.argv[1]), indent=1, ensure_ascii=False))
