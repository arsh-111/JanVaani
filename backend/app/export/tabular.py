"""CSV export: one row per record, plus a codebook that explains every column and every coded value, so a state
MIS / NCD-portal bulk upload (or a spreadsheet) can be filled without guessing. Built from canonical documents."""
from __future__ import annotations

import csv
import io
import json
import zipfile
from typing import Any

from ..forms import fields, load_form, worker_field
from .standards import mapping_for, standards_of

FIXED = [("record_id", "Record id (JanVaani)"), ("form_id", "Form"), ("form_version", "Form version"),
         ("submitted_at", "Submitted (UTC, ISO 8601)"), ("language", "Interview language"),
         ("consent_share", "Family agreed to sharing"), ("consent_notice", "Consent notice version"),
         ("collector", "Field worker"), ("facility_hfr_id", "Facility HFR id"), ("score_total", "Total score"),
         ("score_high_risk", "High risk (score above threshold)")]


def columns(form_id: str) -> list[dict[str, Any]]:
    """The codebook of the form in scope: fixed columns, then one column per question (household members included)."""
    form = load_form()
    std = standards_of({**form, "form_id": form_id})
    out = [{"column": c, "label_en": label, "type": "meta"} for c, label in FIXED]
    for f in fields():
        m = mapping_for(std, f["id"]) or {}
        col = {"column": f["id"], "label_en": f["label"].get("en", ""), "label_mr": f["label"].get("mr", ""),
               "label_hi": f["label"].get("hi", ""), "type": f["type"], "unit": f.get("unit", ""),
               "role": m.get("role") or ("interviewer" if worker_field(f) else ""), "code": " ".join(filter(None, [(m.get("code") or {}).get("system", ""),
                                                                       (m.get("code") or {}).get("code", "")])),
               "values": "; ".join(f"{o['value']} = {o['label'].get('en', '')}" for o in f.get("options", [])),
               "masked": "yes" if f["type"] == "identifier" or f.get("sensitive") else ""}
        if f["type"] == "multi":
            col["values"] += " (several, separated by |)"
        out.append(col)
    return out


def _cell(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, list):
        return "|".join(str(x) for x in v)
    return str(v)


def row(doc: dict[str, Any]) -> dict[str, str]:
    r = {"record_id": doc["record"]["id"], "form_id": doc["form"]["form_id"], "form_version": str(doc["form"]["version"]),
         "submitted_at": doc["record"]["submitted_at"] or "", "language": doc["record"]["language"],
         "consent_share": "yes" if doc["consent"].get("share") else "no",
         "consent_notice": doc["consent"].get("notice_version") or "", "collector": doc["collector"].get("name") or "",
         "facility_hfr_id": doc["facility"].get("hfr_id") or "",
         "score_total": _cell((doc.get("score") or {}).get("total")),
         "score_high_risk": "" if "score" not in doc else ("yes" if doc["score"]["high_risk"] else "no")}
    for a in doc["answers"]:
        r[a["field_id"]] = _cell(a["value"])
    return r


def write_csv(header: list[str], rows: list[dict[str, str]]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=header, extrasaction="ignore", lineterminator="\r\n")
    w.writeheader()
    w.writerows(rows)
    return "﻿" + buf.getvalue()  # BOM: Excel opens Marathi / Hindi text as UTF-8


def bundle_zip(parts: list[tuple[str, list[dict[str, Any]], list[dict[str, str]]]], manifest: dict[str, Any]) -> bytes:
    """A zip with, per form version, records_<form>_v<n>.csv and codebook_<form>_v<n>.csv, and manifest.json."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, cols, rows in parts:
            z.writestr(f"records_{name}.csv", write_csv([c["column"] for c in cols], rows))
            book_cols = ["column", "label_en", "label_mr", "label_hi", "type", "unit", "role", "code", "values", "masked"]
            z.writestr(f"codebook_{name}.csv", write_csv(book_cols, [{k: _cell(c.get(k)) for k in book_cols} for c in cols]))
        z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=1))
    return out.getvalue()
