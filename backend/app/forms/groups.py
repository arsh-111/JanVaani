"""Repeating blocks: the same questions for every member of a household (e.g. the Census household schedule).

form.json keeps each question once, as a *template* in a group:

  "groups": [{"id": "member", "count_field": "household_size", "max": 16, "rows": 8,
              "title": {"en": "Person {n}", "mr": "व्यक्ती {n}", "hi": "व्यक्ति {n}"}}]
  "fields": [..., {"id": "household_size", "type": "int", ...},
                  {"id": "q2_name", "group": "member", ...}, ...]

On load every template becomes one ordinary field per member, `p<k>_<id>` (p1_q2_name, p2_q2_name, ...), in its own
section ("Person k"), asked only while the household has at least k members (`count_field >= k`). Conditions inside
the block refer to the same member's answers. Everything downstream (asking, extraction, validation, review, PDF
filling) therefore works on plain flat answers, exactly as for a single-person form.

layout.json keeps one entry per template: {"kind": "rows", "rows": [<layout of row 1>, <row 2>, ...]}; member k is
written on row ((k-1) mod rows) of sheet ((k-1) div rows): sheets after the first are extra copies of the form.
"""
from __future__ import annotations

import copy
import re
from typing import Any, Callable

TITLE = {"en": "Person {n}", "mr": "व्यक्ती {n}", "hi": "व्यक्ति {n}"}
_INSTANCE = re.compile(r"^p(\d+)_(.+)$")


def instance_id(template_id: str, member: int) -> str:
    return f"p{member}_{template_id}"


def split_instance(field_id: str) -> tuple[int, str] | None:
    m = _INSTANCE.match(field_id)
    return (int(m.group(1)), m.group(2)) if m else None


def _rename(cond: Any, ren: Callable[[str], str]) -> Any:
    if isinstance(cond, dict):
        return {k: (ren(v) if k == "field" else _rename(v, ren)) for k, v in cond.items()}
    if isinstance(cond, list):
        return [_rename(c, ren) for c in cond]
    return cond


def member_title(g: dict[str, Any], k: int) -> dict[str, str]:
    title = {**TITLE, **(g.get("title") or {})}
    return {lang: t.format(n=k) for lang, t in title.items()}


def _instance(t: dict[str, Any], k: int, g: dict[str, Any], tids: set[str]) -> dict[str, Any]:
    f = copy.deepcopy(t)
    ren = lambda x: instance_id(x, k) if x in tids else x  # noqa: E731
    f.update(id=instance_id(t["id"], k), template=t["id"], member=k, section=f"{g['id']}_{k}")
    gate = {"field": g["count_field"], "gte": k}
    cond = _rename(t.get("applies_if"), ren)
    f["applies_if"] = {"all": [gate, cond]} if cond else gate
    if f.get("derived_from"):
        f["derived_from"] = ren(f["derived_from"])
    if f.get("bands_by"):
        f["bands_by"]["field"] = ren(f["bands_by"]["field"])
    who = member_title(g, k)
    f["prompts"] = {lang: f"{who.get(lang, who['en'])}: {p}" for lang, p in (t.get("prompts") or {}).items()}
    return f


def expand(raw: dict[str, Any]) -> None:
    """Replace every group's template fields (and sections) by one copy per member, in place."""
    groups = [g for g in raw.get("groups") or [] if g.get("count_field")]
    if not groups:
        return
    fields = raw["fields"]
    by_group = {g["id"]: [f for f in fields if f.get("group") == g["id"]] for g in groups}
    out: list[dict[str, Any]] = []
    done: set[str] = set()
    for f in fields:
        gid = f.get("group")
        if gid not in by_group:
            out.append(f)
            continue
        if gid in done:
            continue
        done.add(gid)
        g = next(x for x in groups if x["id"] == gid)
        tids = {t["id"] for t in by_group[gid]}
        for k in range(1, int(g.get("max", g.get("rows", 1))) + 1):
            out.extend(_instance(t, k, g, tids) for t in by_group[gid])
    raw["fields"] = out
    secs: list[dict[str, Any]] = []
    for s in raw.get("sections", []):
        g = next((g for g in groups if any(t["section"] == s["id"] for t in by_group[g["id"]])), None)
        if g is None:
            secs.append(s)
        elif not any(x.get("group") == g["id"] for x in secs):  # the block's own section(s) -> one per member
            secs.extend({"id": f"{g['id']}_{k}", "title": member_title(g, k), "group": g["id"], "member": k}
                        for k in range(1, int(g.get("max", g.get("rows", 1))) + 1))
    raw["sections"] = secs


def expand_layout(layout: dict[str, Any], form: dict[str, Any]) -> dict[str, Any]:
    """Per-member layout entries from the template's rows (member k -> row (k-1) % rows, sheet (k-1) // rows)."""
    for f in form["fields"]:
        lay = layout.get(f.get("template", ""))
        if not lay or lay.get("kind") != "rows" or not lay.get("rows"):
            continue
        sheet, row = divmod(f["member"] - 1, len(lay["rows"]))
        inst = copy.deepcopy(lay["rows"][row])
        inst["sheet"] = sheet
        for extra in inst.get("also", []):
            extra["sheet"] = sheet
        layout[f["id"]] = inst
    return layout


def current_member(form: dict[str, Any], pointer: str | None, done: Callable[[str], bool],
                   applies: Callable[[dict[str, Any]], bool]) -> int | None:
    """The member being interviewed: the open question's member, else the first member with an open question."""
    sp = split_instance(pointer) if pointer else None
    if sp:
        return sp[0]
    for f in form["fields"]:
        if f.get("member") and applies(f) and not done(f["id"]):
            return f["member"]
    return None


def resolve_member(form: dict[str, Any], field_id: str | None, member: int | None) -> str | None:
    """Speech matched a question of *some* member (all members share the wording): use the current member's."""
    sp = split_instance(field_id) if field_id else None
    if not sp or member is None:
        return field_id
    fid = instance_id(sp[1], member)
    return fid if fid in form["by_id"] else field_id
