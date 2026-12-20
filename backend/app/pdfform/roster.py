"""Vector-outlined form pages: no text layer, every letter drawn as a filled path (e.g. the Census of India 2011
household schedule). Read from the drawings, with OCR only for the words:

* answer boxes are the white filled rectangles; printed sample boxes (with dark ink inside) are not answers;
* a *roster* is a band of boxes repeating at a fixed vertical pitch (one band per person). Band 0 is the
  template; its boxes are grouped into answer units: a big box (text, several stacked boxes = several lines,
  a small box inside it = the code box), a run of small adjacent boxes (digits; DD MM / YYYY runs = a date)
  or one small box (a code);
* columns start at the black "Q.N" badges above the roster; each column's header is OCR'd from a clean
  black-on-white redraw of the page's glyphs (the "ink" page) - the big lines are the question, the rest help;
* small labels printed inside the band ("4(a)", "9(c)", "a) distance in km.", "District", "Daughter / Son")
  split a column into parts;
* code lists ("Male...1 Female 2", "Q.5 Current marital status: Never married ....1 ...") come from the
  column header and from the panels under the roster;
* boxes above the roster's header are household questions, labelled by the words to their left.

Everything OCR'd is marked for review: the supervisor checks wording, type and codes before publishing.
"""
from __future__ import annotations

import csv
import io
import os
import re
import subprocess
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

import pymupdf

R = lambda r: [round(float(v), 2) for v in r]  # noqa: E731
SMALL = 22.0  # a box at most this wide/high holds one character
_MARK = re.compile(r"^(\d{1,2}|[A-Z])?\s*\(?\s*([a-d])\s*\)[\s*.:]*$")  # 4(a) / (b) / a)
_TITLE = re.compile(r"^\W{0,3}Q[a-z]?\s*\W{0,2}\s*(\d{1,2})(?:\s*\(\s*([a-z])\s*\))?\W*(.*)$|^\W{0,3}(\d{1,2})\s*\(\s*([a-z])\s*\)\W*(.*)$")
_ENTRY = re.compile(r"([A-Za-z][A-Za-z/()&'\- ]*?[A-Za-z)])\s*(?:[.…·,:;_]\s*)*[-–]?\s*[‘'\"]?(\d{1,2})(?=[\s/.,;)]|$)")


_JOIN = {"or", "and", "to", "in", "of", "the", "if", "then", "put", "give", "than", "write", "code", "box"}


def _leader(w: str) -> bool:
    core = w.strip(".…·,:;")
    return (bool(re.fullmatch(r"[eswtcra]{3,}", core)) and core.count("e") >= 2) or (w != core and not core)


def _lum(c) -> float:
    return 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]


def is_vector_page(page: pymupdf.Page) -> bool:
    """No text layer, no pictures, but thousands of filled glyph outlines."""
    if len(page.get_text().strip()) >= 20 or page.get_images():
        return False
    return sum(1 for d in page.get_drawings() if d.get("fill") and d["rect"].width < 30) > 300


# ------------------------------------------------------------------ the page's drawings, sorted
class Sheet:
    """The page's drawings sorted into answer boxes, badges and print, and a clean black-on-white image of the
    print to OCR: the page rendered once per zoom, everything lighter than the ink (green panels, white boxes)
    turned white, box borders and round arrow icons blanked."""

    def __init__(self, page: pymupdf.Page):
        self.page = page
        W = page.rect.width
        self.boxes: list[pymupdf.Rect] = []
        self.badges: list[pymupdf.Rect] = []
        self.ink: list[pymupdf.Rect] = []  # glyph outlines (any dark or mid tone)
        self.blanked: list[pymupdf.Rect] = []  # icons, box borders, headings spanning columns
        self.vlines: list[pymupdf.Rect] = []  # vertical rules: the column separators
        self._images: dict[tuple[int, float], Any] = {}
        dark: list[tuple[float, float]] = []  # centres of small dark print
        bars: list[pymupdf.Rect] = []
        for d in page.get_drawings():
            f, r = d.get("fill"), pymupdf.Rect(d["rect"])
            c = d.get("color")
            if d["type"] == "s" and c and _lum(c) < 0.8 and min(r.width, r.height) < 3:
                if max(r.width, r.height) < 30:
                    self.ink.append(r)  # stems, dots and dashes drawn as strokes
                else:
                    self.blanked.append(r + (-1.2, -1.2, 1.2, 1.2))  # rules and dotted column separators
                    if r.height >= 30:
                        self.vlines.append(r)
                continue
            if not f or d["type"] not in ("f", "fs") or r.width > W * 0.5:
                continue
            if min(f) > 0.99:
                if 10 <= r.width and 10 <= r.height <= 200 and not any(
                        b.x0 <= r.x0 and b.y0 <= r.y0 and r.x1 <= b.x1 and r.y1 <= b.y1 for b in bars):
                    self.boxes.append(r)  # (white letters on a dark title bar are not boxes)
            elif _lum(f) < 0.8:
                if (_lum(f) < 0.35 and 7 <= r.width <= 16 and abs(r.width - r.height) < 1.5
                        and any(it[0] == "c" for it in d["items"])):
                    self.blanked.append(r + (-0.5, -0.5, 0.5, 0.5))  # a round arrow icon, not a letter
                    continue
                if _lum(f) < 0.35 and r.width >= 30 and r.height >= 10:
                    bars.append(r)
                if _lum(f) < 0.35:
                    if 8.5 <= r.width <= 14 and 8.5 <= r.height <= 14 and abs(r.width - r.height) < 1.5:
                        if not any(abs(b.x0 - r.x0) < 1 and abs(b.y0 - r.y0) < 1 for b in self.badges):
                            self.badges.append(r)
                    elif r.width < 30 and r.height < 30:
                        dark.append(((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2))
                if r.width < 60 and r.height < 30:
                    self.ink.append(r)
        # a white box with dark print inside is a printed sample ("0 1 2 ... 9") or a title, not an answer box
        self.boxes = [b for b in self.boxes
                      if not any(b.x0 < x < b.x1 and b.y0 < y < b.y1 for x, y in dark)]
        for b in self.boxes:  # box outlines are not print
            self.blanked += [pymupdf.Rect(b.x0 - 1.6, b.y0 - 1.6, b.x1 + 1.6, b.y0 + 0.8),
                             pymupdf.Rect(b.x0 - 1.6, b.y1 - 0.8, b.x1 + 1.6, b.y1 + 1.6),
                             pymupdf.Rect(b.x0 - 1.6, b.y0 - 1.6, b.x0 + 0.8, b.y1 + 1.6),
                             pymupdf.Rect(b.x1 - 0.8, b.y0 - 1.6, b.x1 + 1.6, b.y1 + 1.6)]

    def image(self, which: int, zoom: float):
        """0: the clean print, 1: the page as it looks; rendered once per zoom (grey numpy array)."""
        import numpy as np

        key = (which, zoom)
        if key not in self._images:
            pix = self.page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csGRAY, alpha=False)
            img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.stride)[:, :pix.width].copy()
            if which == 0:
                # levels: print (even the light green labels, grey ~190) -> black, panels (>= ~212) -> white;
                # the anti-aliased edges in between stay grey, which OCR reads best
                img = np.clip((img.astype(np.int16) - 195) * 15, 0, 255).astype(np.uint8)
                for r in self.blanked:
                    _white(img, r, zoom)
            self._images[key] = img
        return self._images[key]

    def blank(self, rect) -> None:
        """White out print on the clean copy (a heading spanning several columns)."""
        r = pymupdf.Rect(rect)
        self.blanked.append(r)
        for (which, zoom), img in self._images.items():
            if which == 0:
                _white(img, r, zoom)

    def crop(self, rect, zoom: float = 5, page: pymupdf.Page | None = None):
        r = pymupdf.Rect(rect) & self.page.rect
        if r.is_empty or r.width < 3 or r.height < 3:
            return r, None
        img = self.image(1 if page is not None else 0, zoom)
        return r, img[int(r.y0 * zoom):int(r.y1 * zoom), int(r.x0 * zoom):int(r.x1 * zoom)]

    def ocr(self, rect, zoom: float = 5, psm: int = 6, invert: bool = False, digits: bool = False,
            page: pymupdf.Page | None = None) -> list[tuple]:
        """Words (x0, y0, x1, y1, text, line key, confidence) of the clean page inside rect, in page points."""
        return self.ocr_many([dict(rect=rect, zoom=zoom, psm=psm, invert=invert, digits=digits, page=page)])[0]

    def ocr_many(self, jobs: list[dict[str, Any]]) -> list[list[tuple]]:
        """Several OCR crops: cut from one render per page and zoom, recognised in parallel."""
        prepared = []
        for j in jobs:
            zoom = j.get("zoom", 5)
            r, img = self.crop(j["rect"], zoom, j.get("page"))
            if img is None or img.size == 0:
                prepared.append(None)
                continue
            if j.get("invert"):
                img = 255 - img
            pgm = b"P5 %d %d 255\n" % (img.shape[1], img.shape[0]) + img.tobytes()
            prepared.append((pymupdf.Rect(int(r.x0 * zoom) / zoom, int(r.y0 * zoom) / zoom, r.x1, r.y1), zoom,
                             j.get("psm", 6), bool(j.get("digits")), pgm))
        if len(prepared) == 1:
            return [_tesseract(prepared[0])]
        with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 2)) as pool:
            return list(pool.map(_tesseract, prepared))


def _white(img, r: pymupdf.Rect, zoom: float) -> None:
    img[max(0, int(r.y0 * zoom)):max(0, int(r.y1 * zoom) + 1), max(0, int(r.x0 * zoom)):max(0, int(r.x1 * zoom) + 1)] = 255


def _tesseract(job) -> list[tuple]:
    if job is None:
        return []
    r, zoom, psm, digits, png = job
    cmd = ["tesseract", "stdin", "stdout", "--psm", str(psm), "-l", "eng"]
    if os.environ.get("TESSDATA_PREFIX"):
        cmd += ["--tessdata-dir", os.environ["TESSDATA_PREFIX"]]
    if digits:
        cmd += ["-c", "tessedit_char_whitelist=0123456789"]
    try:
        out = subprocess.run([*cmd, "tsv"], input=png, capture_output=True, timeout=60,
                             env={**os.environ, "OMP_THREAD_LIMIT": "1"}).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    words = []
    for row in csv.DictReader(io.StringIO(out.decode("utf-8", "replace")), delimiter="\t", quoting=csv.QUOTE_NONE):
        t = (row.get("text") or "").strip()
        if not t or float(row.get("conf") or -1) < 0:
            continue
        x, y = r.x0 + int(row["left"]) / zoom, r.y0 + int(row["top"]) / zoom
        words.append((x, y, x + int(row["width"]) / zoom, y + int(row["height"]) / zoom, t,
                      (int(row["block_num"]), int(row["par_num"]), int(row["line_num"])), float(row["conf"])))
    return words


@dataclass
class Line:
    text: str
    rect: pymupdf.Rect
    height: float
    conf: float
    words: list = field(default_factory=list)


def lines(words: list[tuple]) -> list[Line]:
    by: dict[tuple, list] = {}
    for w in words:
        by.setdefault(w[5], []).append(w)
    out = []
    for ws in by.values():
        ws.sort(key=lambda w: w[0])
        rect = pymupdf.Rect(min(w[0] for w in ws), min(w[1] for w in ws), max(w[2] for w in ws), max(w[3] for w in ws))
        hs = sorted(w[3] - w[1] for w in ws)
        out.append(Line(" ".join(w[4] for w in ws), rect, hs[len(hs) // 2], sum(w[6] for w in ws) / len(ws), ws))
    return sorted(out, key=lambda ln: (round(ln.rect.y0 / 3), ln.rect.x0))


def entries(text: str) -> dict[int, str]:
    """code -> label of every 'label ....N' in a text; the first label printed before a code wins."""
    text = re.sub(r"\s+", " ", text.replace("…", "...").replace("’", "'"))
    text = re.sub(r"([.…·]{2,})\s*[lI|]\b", r"\g<1>1", text)  # OCR: "School......l"
    text = re.sub(r"([.…·]{2,})\s*0+(\d)\b", r"\1\2", text)  # OCR: "Widowed .....03"
    text = " ".join(w for w in text.split() if not _leader(w))  # dot leaders read as "eeeseesee" / "wees"
    first: dict[int, str] = {}
    for m in _ENTRY.finditer(text):
        raw = m.group(1).strip(" -/(").strip()
        if re.search(r"\bcodes?$|(?:^|\s)\d+(?:\s|$)", raw, re.I):  # "than code 1", "Column 2 of section"
            continue
        label = re.sub(r"^(?:or|and|if|put|than|give)\s+", "", raw, flags=re.I).strip()
        words = label.split()
        if len(words) > 4:  # instructions run into the label: keep it from its last capitalised word
            caps = [i for i, w in enumerate(words) if w[:1].isupper()]
            label = " ".join(words[caps[-1]:] if caps else words[-3:])
        code = int(m.group(2))
        if len(label) >= 2 and code not in first and label.lower() not in _JOIN:
            first[code] = label
    return first


def code_list(first: dict[int, str]) -> list[dict[str, str]]:
    """Only a run of codes from 0 or 1 (one missing code tolerated: OCR may lose a line) is a code list."""
    out: list[dict[str, str]] = []
    k, missed = (0 if 0 in first and 1 not in first else 1), 0
    while k in first or (missed == 0 and k + 1 in first):
        if k in first:
            out.append({"code": str(k), "text": first[k]})
        else:
            missed += 1
        k += 1
    if 0 in first and out and not any(c["code"] == "0" for c in out):  # "No Travel ... 0" printed last
        out.append({"code": "0", "text": first[0]})
    return out if len(out) >= 2 else []


def codes_in(text: str) -> list[dict[str, str]]:
    """'Male...1 Female 2 Other...3' / 'Yes-1/No-2' / 'Never married  1 Currently married  2' -> [{code, text}]."""
    return code_list(entries(text))


# ------------------------------------------------------------------ geometry
def _same(a: pymupdf.Rect, b: pymupdf.Rect, t: float = 0.8) -> bool:
    return abs(a.x0 - b.x0) < t and abs(a.width - b.width) < t and abs(a.height - b.height) < t


def find_rows(boxes: list[pymupdf.Rect]) -> tuple[float, float, int, list[pymupdf.Rect]] | None:
    """(top, pitch, count, boxes of band 0) of a block of identical rows, or None."""
    dys: Counter = Counter()
    for a in boxes:
        for b in boxes:
            dy = b.y0 - a.y0
            if 15 < dy < 300 and _same(a, b):
                dys[round(dy)] += 1
    if not dys:
        return None
    p0, _ = dys.most_common(1)[0]
    exact = [b.y0 - a.y0 for a in boxes for b in boxes if _same(a, b) and abs(b.y0 - a.y0 - p0) < 1.5]
    pitch = sum(exact) / len(exact)
    rep = [a for a in boxes if any(_same(a, b) and abs(abs(b.y0 - a.y0) - pitch) < 1.5 for b in boxes)]
    if len(rep) < 6:
        return None
    top = min(r.y0 for r in rep)
    count = 1 + max(int((r.y0 - top + 1) // pitch) for r in rep)
    if count < 3:
        return None
    band0 = [r for r in rep if r.y0 < top + pitch - 1]
    return top, pitch, count, sorted(band0, key=lambda r: (r.x0, r.y0))


@dataclass
class Unit:
    rects: list  # boxes, in writing order
    kind: str  # text | comb | box
    code_rect: pymupdf.Rect | None = None
    lines: int = 1  # stacked text boxes
    sub: str = ""  # small label printed in/above it
    marker: str = ""  # "a" of 4(a)

    @property
    def rect(self) -> pymupdf.Rect:
        r = pymupdf.Rect(self.rects[0])
        for x in self.rects[1:]:
            r |= x
        return r

    @property
    def cx(self) -> float:
        return (self.rect.x0 + self.rect.x1) / 2


def _small(r: pymupdf.Rect) -> bool:
    return r.width <= SMALL and r.height <= SMALL


def units_of(boxes: list[pymupdf.Rect]) -> list[Unit]:
    bigs = [b for b in boxes if not _small(b)]
    hosts: dict[int, pymupdf.Rect] = {}
    smalls = []
    for s in boxes:
        if not _small(s):
            continue
        host = next((i for i, b in enumerate(bigs) if b.contains(s)), None)
        if host is not None:
            hosts[host] = s
        else:
            smalls.append(s)
    smalls.sort(key=lambda r: (round(r.y0), r.x0))
    runs: list[list[pymupdf.Rect]] = []
    for s in smalls:  # adjacent boxes of one size on one line: one number written digit by digit
        last = runs[-1][-1] if runs else None
        if last and abs(s.y0 - last.y0) < 1.5 and _same_size(s, last) and -0.5 <= s.x0 - last.x1 <= 4:
            runs[-1].append(s)
        else:
            runs.append([s])
    merged: list[list[pymupdf.Rect]] = []  # "DD - MM": two pairs either side of a printed dash
    for run in runs:
        prev = merged[-1] if merged else None
        below = any(len(r) == 4 and abs(r[0].x0 - prev[0].x0) < 2 and _same_size(r[0], prev[0])
                    and 0 < r[0].y0 - prev[0].y1 < 10 for r in runs) if prev else False  # YYYY under it
        if (prev and below and len(prev) == 2 and len(run) == 2 and abs(run[0].y0 - prev[-1].y0) < 1.5
                and _same_size(run[0], prev[-1]) and run[0].x0 - prev[-1].x1 <= 14):
            prev.extend(run)
        else:
            merged.append(run)
    stacked: list[list[pymupdf.Rect]] = []  # DDMM over YYYY: one date
    for run in merged:
        prev = next((p for p in stacked if len(p) >= 2 and len(run) >= 2 and abs(p[0].x0 - run[0].x0) < 2
                     and _same_size(p[0], run[0]) and 0 < run[0].y0 - p[-1].y1 < 10), None)
        if prev:
            prev.extend(run)
        else:
            stacked.append(run)
    units = [Unit(rects=run, kind="comb" if len(run) > 1 else "box") for run in stacked]
    for i, b in enumerate(sorted(bigs, key=lambda r: (r.x0, r.y0))):
        host = next((k for k, x in enumerate(bigs) if x == b), None)
        units.append(Unit(rects=[b], kind="text", code_rect=hosts.get(host)))
    return sorted(units, key=lambda u: (u.rect.x0, u.rect.y0))


def _same_size(a: pymupdf.Rect, b: pymupdf.Rect) -> bool:
    return abs(a.width - b.width) < 1 and abs(a.height - b.height) < 1


def label_units(units: list[Unit], words: list[tuple], top: float) -> None:
    """Attach the small printed labels of the roster band: markers ("4(a)", "b)") and names ("District")."""
    for w in words:
        t = w[4].strip()
        cx, cy = (w[0] + w[2]) / 2, (w[1] + w[3]) / 2
        mark = _MARK.match(t)
        if mark and cy < top - 1 and any(x[5] == w[5] and x[0] < w[0] and not _MARK.match(x[4]) for x in words):
            mark = None  # "... against 4(b)": a reference in the header text, not a label of the boxes
        if mark:  # left of its boxes on the same line, or just above them
            near = [u for u in units if (u.rects[0].y0 - 4 <= cy <= u.rects[0].y1 + 2 and 0 <= u.rect.x0 - w[2] < 30)
                    or (0 <= u.rect.y0 - w[3] < 18 and u.rect.x0 - 6 <= cx <= u.rect.x1 + 6)]
            over = [u for u in near if u.rect.x0 - 2 <= cx <= u.rect.x1 + 2]
            if over or near:
                min(over or near, key=lambda u: abs(u.rect.x0 - w[2]) + abs(u.rect.y0 - w[1])).marker = mark.group(2)
            continue
        if cy < top or not re.search(r"[A-Za-z]{3,}", t):
            continue
        host = next((u for u in units if any(r.contains(pymupdf.Point(cx, cy)) for r in u.rects)), None)
        if host is None:  # just above a box
            host = next((u for u in units for r in u.rects
                         if 0 <= r.y0 - w[3] < 9 and r.x0 - 4 <= cx <= r.x1 + 4), None)
        if host is not None:
            host.sub = (host.sub + " " + t).strip()


def stack_lines(units: list[Unit]) -> list[Unit]:
    """Text boxes stacked under each other without their own labels are one answer written over several lines."""
    out: list[Unit] = []
    for u in sorted(units, key=lambda u: (u.rect.x0, u.rect.y0)):
        prev = out[-1] if out else None
        if (prev and u.kind == prev.kind == "text" and not u.sub and not prev.sub and not u.marker
                and abs(prev.rects[-1].x0 - u.rects[0].x0) < 1 and abs(prev.rects[-1].width - u.rects[0].width) < 1
                and 0 <= u.rects[0].y0 - prev.rects[-1].y1 < 4):
            prev.rects.append(u.rects[0])
            prev.lines += 1
        else:
            out.append(u)
    return out


def _split_subs(units: list[Unit]) -> list[Unit]:
    """A run of boxes each with its own word over it (Daughter | Son) is that many separate numbers."""
    out = []
    for u in units:
        if u.kind == "comb" and u.sub and len(u.sub.split()) == len(u.rects) and len(u.rects) <= 4:
            out.extend(Unit(rects=[r], kind="box", sub=s) for r, s in zip(u.rects, u.sub.split()))
        else:
            out.append(u)
    return out


# ------------------------------------------------------------------ headers and code lists
def _density(sh: Sheet, r: pymupdf.Rect) -> float:
    """Share of dark pixels in a line's box: bold print is about half again as dark as regular print."""
    _, img = sh.crop(r, 5)
    return float((img < 128).mean()) if img is not None and img.size else 0.0


def _header(sh: Sheet, rect, skip_y: float, words: list[tuple] | None = None) -> tuple[str, list[str], float]:
    """(question, help text, OCR confidence) of a column header: the first run of bold lines is the question."""
    clip = pymupdf.Rect(rect)
    words = sh.ocr(clip) if words is None else words
    ls = [ln for ln in lines(words) if ln.rect.y0 > skip_y and re.search(r"[A-Za-z]{2,}", ln.text)]
    if not ls:
        return "", [], 0.0
    dens = [_density(sh, ln.rect) for ln in ls]
    # cut by the clip: starts left of the column's own "Q." (or right at the edge) or runs into the right edge
    cut = [ln.rect.x0 <= clip.x0 + 0.5 or ln.rect.x1 >= clip.x1 - 0.5 for ln in ls]
    # a bold line cut by the column edge is a heading over several columns: not this column's text at all
    keep = [not (d >= 0.37 and c) for d, c in zip(dens, cut)]
    ls, dens, cut = ([x for x, k in zip(v, keep) if k] for v in (ls, dens, cut))
    if not ls:
        return "", [], 0.0
    bold = [d >= 0.37 and not c and not entries(ln.text) for ln, d, c in zip(ls, dens, cut)]
    first = next((i for i, b in enumerate(bold[:5]) if b), None)
    if first is None:  # no line clearly bold: the densest whole line of the first three
        cand = [i for i in range(min(3, len(ls))) if not cut[i] and not entries(ls[i].text)]
        best = max(cand, key=lambda i: dens[i], default=None)
        if best is not None and dens[best] >= 0.3:
            first = best
            bold[first] = True
    title: list[Line] = []
    if first is not None:
        end = first
        while end < len(ls) and bold[end]:
            end += 1
        title = ls[first:end]
    rest = [ln for ln in ls if ln not in title]
    alnum = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
    lead_keep, trail_keep = set(alnum + "("), set(alnum + ")?.")

    def clean(s: str) -> str:  # trim leading junk (keep '(') and trailing junk (keep ')?.'), linear time
        i, j = 0, len(s)
        while i < j and s[i] not in lead_keep:
            i += 1
        while j > i and s[j - 1] not in trail_keep:
            j -= 1
        return s[i:j]

    conf = sum(ln.conf for ln in ls) / len(ls) / 100
    return clean(" ".join(ln.text for ln in title)), [clean(ln.text) for ln in rest if clean(ln.text)], conf


def _part_label(lines_: list[str], letter: str) -> str:
    """'4(a) Date of birth' -> 'Date of birth'; a marker alone on its line, or a line running on in lower case
    ('9(a) Is this person mentally / physically' + 'disabled?'), takes the next line(s) too."""
    pat = re.compile(rf"(?:^|\s)(?:[0-9A-Z]{{1,2}}\s*)?\(?\s*{letter}\s*\)\*?\s*([A-Z].*|$)")  # 4(a), OCR: A(a)
    for i, ln in enumerate(lines_):
        m = pat.search(ln)
        if not m:
            continue
        text = re.split(r"\s(?:\d{1,2}\s*)?\(?[a-d]\)", m.group(1))[0].strip()
        for nxt in lines_[i + 1:i + 6]:
            if text and (text.endswith(("?", ".")) or not re.match(r"[a-z]", nxt) or re.match(r"(give|write)\b", nxt)):
                break
            if re.search(r"\(?[a-d]\)", nxt):
                break
            text = f"{text} {nxt}".strip()
        return " ".join(text.split()[:14]).strip(" .:")
    return ""


def footer_codes(sh: Sheet, rect: pymupdf.Rect) -> dict[str, list[dict[str, str]]]:
    """Code lists printed in panels under the roster: 'Q.5 Current marital status  Never married ......1 ...'.
    Titles are read from the page itself (the arrow icons next to them confuse OCR on the clean copy), the
    entries from the clean copy; a strip of entries without a title continues the strip on its left."""
    spans = sorted((r.x0, r.x1) for r in sh.ink if rect.contains(pymupdf.Point((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2)))
    strips: list[list[float]] = []
    for x0, x1 in spans:  # columns of print separated by empty space
        if strips and x0 <= strips[-1][1] + 5:
            strips[-1][1] = max(strips[-1][1], x1)
        else:
            strips.append([x0, x1])
    strips = [st for st in strips if st[1] - st[0] >= 25]
    clips = [(x0 - 2, rect.y0, x1 + 2, rect.y1) for x0, x1 in strips]
    got = sh.ocr_many([{"rect": c, "zoom": z} for c in clips for z in (5, 4)])
    found: dict[str, dict[int, str]] = {}
    last: tuple[float, str] | None = None  # (x1, key) of the last titled strip
    for i, (x0, x1) in enumerate(strips):
        passes = [lines(got[2 * i]), lines(got[2 * i + 1])]
        titles = []
        for ln in passes[0]:
            m = _TITLE.match(ln.text.replace("’", "'"))
            if m:
                titles.append((ln.rect.y1, (m.group(1) or m.group(4)) + (m.group(2) or m.group(5) or "")))
        if titles:
            last = (x1, titles[-1][1])
        elif last and x0 - last[0] < 25:  # second column of the same list (Q.9: In Seeing ... | Mental ...)
            titles = [(rect.y0, last[1])]
            last = None
        else:
            last = None
            continue
        for ocr in passes:
            pending = ""
            for ln in ocr:
                key = next((k for y, k in reversed(titles) if ln.rect.y0 >= y - 2), None)
                t = ln.text.replace("’", "'").strip()
                if key is None or t.startswith("(") or _TITLE.match(t):
                    continue
                e = entries(pending + " " + t if pending else t)
                if e:
                    for code, label in e.items():  # two readings: keep the one with more letters
                        old = found.setdefault(key, {}).get(code)
                        if old is None or sum(map(str.isalpha, label)) > sum(map(str.isalpha, old)):
                            found[key][code] = label
                    pending = ""
                elif re.fullmatch(r"[A-Z][A-Za-z ]{2,24}", t):  # "Single" + "worker.... 3"
                    pending = t
    out = {k: code_list(v) for k, v in found.items()}
    return {k: v for k, v in out.items() if v}


# ------------------------------------------------------------------ the page
def read_page(page: pymupdf.Page, pno: int) -> dict[str, Any]:
    """Household questions, the roster's member questions (band 0 places + pitch) and code lists of one page."""
    sh = Sheet(page)
    rows = find_rows(sh.boxes)
    out: dict[str, Any] = {"household": [], "members": [], "codes": {}, "title": ""}
    if rows is None:
        return out
    top, pitch, count, band0 = rows
    bottom = top + pitch * count
    out["rows"] = {"top": round(top, 2), "pitch": round(pitch, 3), "count": count}
    hb = [b for b in sh.badges if b.y1 <= top and b.y0 > top - 250]
    if hb:
        line = Counter(round(b.y0 / 3) for b in hb).most_common(1)[0][0]
        hb = sorted((b for b in hb if round(b.y0 / 3) == line), key=lambda b: b.x0)
    hdr_y0 = (hb[0].y0 - 3) if hb else top - 120

    units = units_of(band0)
    # a column starts at the dotted rule left of its badge (else just before its "Q."): print inside a column never
    # touches its rules, so a line cut at a column edge belongs to a heading over several columns
    seps = sorted({round((v.x0 + v.x1) / 2, 1) for v in sh.vlines if v.y0 < top and v.y1 > hdr_y0 + 10})
    starts = [max((x for x in seps if b.x0 - 40 < x < b.x0 - 4), default=b.x0 - 13) for b in hb]
    right = max(u.rect.x1 for u in units) + 8
    # independent reads in one parallel batch: band labels, headings over columns, the title, badge numbers
    band = (20, 5, page.rect.width - 20, min(hdr_y0, (min(b.y0 for b in sh.boxes) if sh.boxes else 70) - 1))
    got = sh.ocr_many([{"rect": (band0[0].x0 - 40, top - 14, page.rect.width - 20, top + pitch), "psm": 11},
                       {"rect": (starts[0] if starts else 20, hdr_y0, right, top - 1), "psm": 11},
                       {"rect": band, "psm": 11}, {"rect": band, "psm": 11, "invert": True},
                       *[dict(rect=b + (-2, -2, 2, 2), zoom=6, psm=8, invert=True, page=sh.page) for b in hb]])
    band_words, heading_words, title_words = got[0], got[1], got[2] + got[3]
    label_units(units, band_words, top)
    units = _split_subs(stack_lines(units))

    # columns: one per Q badge; boxes left of the first badge are columns of their own (serial number, name)
    cols: list[dict[str, Any]] = []
    lead = [u for u in units if not starts or u.cx < starts[0]]
    for i, u in enumerate(lead):
        x0 = (lead[i - 1].rect.x1 + 2) if i else max(20, u.rect.x0 - 6)
        x1 = (lead[i + 1].rect.x0 - 2) if i + 1 < len(lead) else (starts[0] if starts else u.rect.x1 + 6)
        cols.append({"x0": x0, "x1": x1, "q": "", "units": [u]})
    nums = _badge_numbers(got[4:])
    for i, b in enumerate(hb):
        x0, x1 = starts[i], starts[i + 1] if i + 1 < len(hb) else right
        cols.append({"x0": x0, "x1": x1, "q": nums[i], "units": [u for u in units if x0 <= u.cx < x1 and u not in lead]})

    for ln in lines(heading_words) if starts else []:
        segs: list[list[tuple]] = []
        for w in ln.words:  # words closer than a wide space belong to one phrase
            if segs and w[0] - segs[-1][-1][2] < 0.9 * (w[3] - w[1]):
                segs[-1].append(w)
            else:
                segs.append([w])
        for seg in segs:
            r = pymupdf.Rect(seg[0][0], min(w[1] for w in seg), seg[-1][2], max(w[3] for w in seg))
            if (len(seg) >= 2 and any(r.x0 < x - 20 and r.x1 > x + 20 for x in starts[1:])
                    and not any(re.search(r"\d", w[4]) for w in seg) and _density(sh, r) >= 0.3):
                # a heading over several columns: bold words only ("Female 2  4(a) Date of birth" is two columns)
                sh.blank(r + (-1, -1, 1, 1))  # a heading over several columns
    codes_foot = footer_codes(sh, pymupdf.Rect(20, bottom - 8, page.rect.width - 20, page.rect.height - 8))
    out["codes"] = codes_foot
    cols = [c for c in cols if c["units"]]
    head_words = sh.ocr_many([{"rect": (c["x0"], hdr_y0, c["x1"], top - 1)} for c in cols])
    for col, words in zip(cols, head_words):
        title, help_lines, conf = _header(sh, (col["x0"], hdr_y0, col["x1"], top - 1),
                                          skip_y=(hb[0].y1 + 1) if hb else 0, words=words)
        help_text = " ".join(help_lines)
        q = col["q"]
        parts: list[tuple[str, str, list[Unit]]] = []  # (part letter / sub label, label, units)
        marked = [u for u in col["units"] if u.marker]
        subbed = [u for u in col["units"] if u.sub]
        if marked:
            for u in col["units"]:
                nxt = chr(ord(parts[-1][0]) + 1) if parts else "a"
                if not u.marker and parts and re.search(rf"\(\s*{nxt}\s*\)", title + " " + help_text):
                    u.marker = nxt  # 8(b): its label printed only in the header
                if (u.marker and not any(x[0] == u.marker for x in parts)) or not parts:
                    letter = u.marker or "a"
                    parts.append((letter, _part_label([title, *help_lines], letter) or title, [u]))
                else:
                    parts[-1][2].append(u)
        elif len(subbed) >= 2:
            for u in col["units"]:
                if u.sub or not parts:
                    parts.append((u.sub, f"{title} - {u.sub}" if u.sub else title, [u]))
                else:
                    parts[-1][2].append(u)
        else:
            parts.append(("", title, col["units"]))
        for key, label, us in parts:
            letter = key if len(key) == 1 else ""
            seg = help_text
            if letter:  # the codes printed in this part's own instructions
                m = re.search(rf"\(\s*{letter}\s*\)(.*?)(?=\([a-d]\)|$)", help_text)
                seg = m.group(1) if m else (help_text if len(parts) == 1 else "")
            elif len(parts) > 1:
                seg = ""
            codes = codes_in(seg) or ((codes_foot.get(q + letter) or codes_foot.get(q)) if q else None)
            item = _member_item(us, label or col["q"], help_text, codes, q, key, pno, conf)
            if item:
                out["members"].append(item)
    for it in out["members"]:
        it["rows"] = {"pitch": out["rows"]["pitch"], "count": count}

    out["household"] = _household(sh, [b for b in sh.boxes if b.y1 < hdr_y0 - 2], pno)
    head = [ln for ln in lines([w for w in title_words if w[6] >= 70])
            if sum(ch.isalpha() for ch in ln.text) >= 0.7 * len(ln.text.replace(" ", "")) and len(ln.text) > 6]
    if head:
        big = max(ln.height for ln in head)
        out["title"] = " ".join(dict.fromkeys(w for t in (ln.text for ln in sorted((ln for ln in head if ln.height >= 0.7 * big),
                                                                       key=lambda ln: ln.rect.x0)) for w in t.split()))
    return out


def _badge_numbers(read: list[list[tuple]]) -> list[str]:
    """Question numbers of the badges (OCR'd white on black): the consecutive numbering most of them agree with."""
    badges = read
    raw = []
    for ws in read:
        t = re.sub(r"\D", "", "".join(w[4] for w in ws))
        raw.append(int(t) if t and len(t) <= 2 else None)
    votes = Counter(n - i for i, n in enumerate(raw) if n is not None)
    if not votes:
        return [""] * len(badges)
    start, agree = votes.most_common(1)[0]
    if agree >= max(2, len(badges) // 3):
        return [str(start + i) for i in range(len(badges))]
    return [str(n) if n is not None else "" for n in raw]


def _member_item(us: list[Unit], label: str, help_text: str, codes, q: str, key: str, pno: int,
                 conf: float) -> dict[str, Any] | None:
    main = next((u for u in us if u.kind == "text"), us[0])
    place: dict[str, Any] = {"page": pno}
    if main.kind == "text":
        answer = "code" if codes and main.code_rect is not None else "text"
        if answer == "code":
            place.update(kind="code", rect=R(main.code_rect), text_rect=R(main.rects[0]))
        else:
            place.update(kind="text", rect=R(main.rects[0]))
            if len(main.rects) > 1:
                place["lines"] = [R(r) for r in main.rects]
    elif main.kind == "comb":
        n = len(main.rects)
        is_date = n == 8 and (re.search(r"date|birth", label + " " + help_text, re.I) is not None or len(
            {round(r.y0) for r in main.rects}) == 2)
        if codes and not is_date:  # "give maximum three codes in boxes": several codes, one per box
            answer = "codes"
        else:
            answer = "date" if is_date else "digits"
        place.update(kind="comb", rects=[R(r) for r in main.rects])
        if is_date:
            place["date"] = "DDMMYYYY"
    else:
        answer = "code" if codes else "digits"
        place.update(kind="code" if codes else "comb", **({"rect": R(main.rects[0])} if codes else
                                                          {"rects": [R(main.rects[0])]}))
    extra = [u for u in us if u is not main]
    if extra and place["kind"] == "code" and all(u.kind == "box" for u in extra):  # M | F | O boxes: one of them
        place["alt_rects"] = [R(u.rects[0]) for u in extra]
    return {"kind": "slot", "page": pno, "label": label.strip(), "help": help_text, "qno": q, "part": key,
            "answer": answer, "codes": codes or [], "place": place, "group": "member", "section": "Members",
            "confidence": round(conf, 2), "needs_review": True,
            "serial": not q and bool(re.search(r"serial", label, re.I))}


def _slot_label(ws: list[tuple]) -> tuple[str, str, list[dict[str, str]], float]:
    """(label, hint in brackets, codes, confidence) from the words left of a line of boxes."""
    ls = lines(ws)
    text = " ".join(ln.text for ln in ls)
    codes = codes_in(text)
    label = re.sub(r"\s+", " ", _ENTRY.sub(" ", text.replace("…", "...")) if codes else text).strip(" :.-")
    label = re.sub(r"^[^A-Za-z(]+", "", label)
    if label.count(")") > label.count("("):  # "...Household Column 8 of section 2)": the bracket's start was cut
        label = re.split(r"\s(?=\S*\d)", label)[0]
    hint = " ".join(re.findall(r"\([^)]*\)?", label))
    label = re.sub(r"\([^)]*\)?", "", label).strip(" ,:.-") or label
    conf = sum(ln.conf for ln in ls) / len(ls) / 100 if ls else 0.0
    return label, hint, codes, conf


def _household(sh: Sheet, boxes: list[pymupdf.Rect], pno: int) -> list[dict[str, Any]]:
    """Boxes above the roster: each line of adjacent boxes is one answer; its label is the print to its left."""
    slots: list[list[pymupdf.Rect]] = []
    for b in sorted(boxes, key=lambda r: (round((r.y0 + r.y1) / 6), r.x0)):
        last = slots[-1][-1] if slots else None
        if last and abs((b.y0 + b.y1) / 2 - (last.y0 + last.y1) / 2) < 4 and 0 <= b.x0 - last.x1 <= 12:
            slots[-1].append(b)
        else:
            slots.append([b])
    spans = []  # (slot rect, nearest label start, furthest label start)
    for slot in slots:
        r = pymupdf.Rect(slot[0])
        for x in slot[1:]:
            r |= x
        prev = [s[-1].x1 + 1 for s in slots if s is not slot and abs((s[-1].y0 + s[-1].y1) / 2 - (r.y0 + r.y1) / 2) < 12
                and s[-1].x1 <= r.x0]
        bound = max([20.0, *prev])
        spans.append((r, max(bound, r.x0 - 80), max(bound, r.x0 - 160)))
    jobs = sh.ocr_many([{"rect": (far - 60, r.y0 - 6, r.x0 - 1, r.y1 + 6)} for r, _, far in spans])
    items = []
    for slot, (r, near, far), words in zip(slots, spans, jobs):
        label, hint, codes, conf = _slot_label([w for w in words if w[0] >= near - 1])
        if not label:  # the label sits further left ("Type of Household:  Normal ...1")
            label, hint, codes, conf = _slot_label([w for w in words if w[0] >= far - 1])
        if not label:
            continue
        bigs = [b for b in slot if not _small(b)]
        place: dict[str, Any] = {"page": pno}
        if codes and len(slot) == 1:
            answer = "code"
            place.update(kind="code", rect=R(slot[0]))
        elif bigs:
            answer = "text"
            place.update(kind="text", rect=R(bigs[0]))
        else:
            answer = "digits"
            place.update(kind="comb", rects=[R(b) for b in slot])
        items.append({"kind": "slot", "page": pno, "label": label, "help": hint, "qno": "", "part": "",
                      "answer": answer, "codes": codes if answer == "code" else [], "place": place, "group": None,
                      "section": "Household", "confidence": round(conf, 2), "needs_review": True, "serial": False})
    return items


if __name__ == "__main__":  # python -m app.pdfform.roster form.pdf -> what was read
    import json
    import sys

    d = pymupdf.open(sys.argv[1])
    for p in d:
        if is_vector_page(p):
            print(json.dumps(read_page(p, p.number), indent=1, ensure_ascii=False))
