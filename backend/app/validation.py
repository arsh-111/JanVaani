"""Pydantic v2 validation built dynamically from the form JSON.

Per-field types/ranges come from a model generated with `create_model`; cross-field rules
(waist band by sex, B2 only for females, A1 band vs age) are checked explicitly.
"""
from __future__ import annotations

import re
from datetime import date
from functools import lru_cache
from typing import Annotated, Any, Literal, Optional

from pydantic import (AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter,
                      ValidationError, create_model)

from .forms import applies, fields, load_form

IssueCode = Literal["missing", "invalid", "out_of_range", "contradiction"]


class ValidationIssue(BaseModel):
    field_id: str
    code: IssueCode
    message: str
    detail: str = ""


class ValidationWarning(BaseModel):
    field_id: str
    code: str
    message: str


def _check_identifier(v: str) -> str:
    v = v.strip().upper().replace(" ", "").replace("-", "")
    if v.isdigit():
        if len(v) != 12:
            raise ValueError("Aadhaar must be exactly 12 digits")
        return v
    if re.fullmatch(r"[A-Z]{3}\d{7}", v):
        return v
    if re.fullmatch(r"[A-Z0-9]{6,20}", v) and not v.isalpha():
        return v
    raise ValueError("Identifier must be a 12-digit Aadhaar, a voter ID like ABC1234567, or a UID")


def _annotation(f: dict[str, Any]) -> Any:
    v = f.get("validation", {})
    t = f["type"]
    if t == "text":
        return Annotated[str, StringConstraints(strip_whitespace=True, min_length=v.get("min_length", 1),
                                                max_length=v.get("max_length", 500))]
    if t == "int":
        return Annotated[int, Field(ge=v.get("min"), le=v.get("max"), strict=False)]
    if t == "number":
        return Annotated[float, Field(ge=v.get("min"), le=v.get("max"))]
    if t in ("choice", "yesno"):
        return Literal[tuple(o["value"] for o in f["options"])]  # type: ignore[misc]
    if t == "multi":
        return Annotated[list[Literal[tuple(o["value"] for o in f["options"])]], Field(min_length=1)]  # type: ignore[misc]
    if t == "phone":
        return Annotated[str, StringConstraints(strip_whitespace=True, pattern=v.get("pattern", r"^\d{10}$"))]
    if t == "date":
        return date
    if t == "identifier":
        return Annotated[str, AfterValidator(_check_identifier)]
    if t == "derived":
        return int
    raise ValueError(f"unknown field type {t}")


@lru_cache(maxsize=1)
def record_model() -> type[BaseModel]:
    """The CBAC record model, generated from the form read from the official PDF. Every field is Optional; required-ness is applied
    separately because it depends on applies_if (B2 is required only for women)."""
    defs = {f["id"]: (Optional[_annotation(f)], None) for f in fields()}
    return create_model("CBACRecord", __config__=ConfigDict(extra="ignore"), **defs)  # type: ignore[call-overload]


@lru_cache(maxsize=64)
def _adapter(field_id: str) -> TypeAdapter:
    return TypeAdapter(_annotation(load_form()["by_id"][field_id]))


_RANGE_ERRORS = {"greater_than", "greater_than_equal", "less_than", "less_than_equal", "too_short", "too_long",
                 "string_too_short", "string_too_long"}


def _issue_from_error(field_id: str, err: dict[str, Any]) -> ValidationIssue:
    etype = err.get("type", "")
    f = load_form()["by_id"][field_id]
    label = f["label"]["en"]
    if etype == "missing":
        return ValidationIssue(field_id=field_id, code="missing", message=f"{label} is required")
    if etype in _RANGE_ERRORS:
        v = f.get("validation", {})
        lo, hi = v.get("min", v.get("min_length", "")), v.get("max", v.get("max_length", ""))
        return ValidationIssue(field_id=field_id, code="out_of_range", message=f"{label}: {err.get('msg')}", detail=f"{lo}-{hi}")
    if etype == "string_pattern_mismatch" and f["type"] == "phone":
        return ValidationIssue(field_id=field_id, code="invalid", message=f"{label} must be a 10-digit mobile number",
                               detail="10 digits")
    msg = str(err.get("msg", "invalid value")).removeprefix("Value error, ")
    return ValidationIssue(field_id=field_id, code="invalid", message=f"{label}: {msg}")


def _empty(value: Any) -> bool:
    return value is None or value == "" or value == []


def validate_value(field_id: str, value: Any) -> tuple[Any, list[ValidationIssue]]:
    """Type/range/membership check for a single field. Returns (coerced_value, issues)."""
    f = load_form()["by_id"][field_id]
    if _empty(value):
        return None, ([_issue_from_error(field_id, {"type": "missing"})] if f.get("required") else [])
    try:
        coerced = _adapter(field_id).validate_python(value)
    except ValidationError as e:
        return None, [_issue_from_error(field_id, e.errors()[0])]
    if isinstance(coerced, date):
        coerced = coerced.isoformat()
    if isinstance(coerced, float) and coerced.is_integer():
        coerced = int(coerced)
    return coerced, []


def age_band_score(age: Any) -> int | None:
    if not isinstance(age, int):
        return None
    for band in load_form()["by_id"]["a1_age"]["bands"]:
        if band["min"] <= age <= band["max"]:
            return band["score"]
    return None


def cross_field_issues(answers: dict[str, Any], only: str | None = None) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    sex = answers.get("sex")
    for f in fields():  # B2 only for females
        if f["section"] == "B2" and answers.get(f["id"]) is not None and sex is not None and sex != "F":
            issues.append(ValidationIssue(field_id=f["id"], code="contradiction",
                                          message=f"{f['label']['en']}: Part B2 applies only to women", detail="sex is not F"))
    # waist band depends on sex. Checked on the whole record only: questions can be asked in any order (Listen mode),
    # so a waist answered before sex is accepted now and scored once sex is known.
    if answers.get("a4_waist") is not None and sex is None and only is None:
        issues.append(ValidationIssue(field_id="a4_waist", code="contradiction",
                                      message="Waist score depends on sex, which is not recorded yet", detail="sex missing"))
    a1 = answers.get("a1_age")  # A1 band must match the age
    if a1 is not None and answers.get("age") is not None and a1 != age_band_score(answers["age"]):
        issues.append(ValidationIssue(field_id="a1_age", code="contradiction",
                                      message="A1 age score does not match the recorded age", detail=f"age {answers['age']}"))
    if only:
        issues = [i for i in issues if i.field_id == only]
    return issues


def warnings_for(answers: dict[str, Any]) -> list[ValidationWarning]:
    out = []
    age = answers.get("age")
    if isinstance(age, int) and age < load_form()["by_id"]["age"]["validation"]["warn_below"]:
        out.append(ValidationWarning(field_id="age", code="outside_target",
                                     message="Age below 30: outside the CBAC target group (30+). Not blocking."))
    return out


def validate_field(field_id: str, value: Any, answers: dict[str, Any]) -> tuple[Any, list[ValidationIssue]]:
    coerced, issues = validate_value(field_id, value)
    if issues:
        return None, issues
    trial = {**answers, field_id: coerced}
    return coerced, cross_field_issues(trial, only=field_id)


def validate_record(answers: dict[str, Any]) -> list[ValidationIssue]:
    """Full-record validation (before review, on PATCH and on submit)."""
    by_id = load_form()["by_id"]
    issues: list[ValidationIssue] = []
    applicable = {f["id"] for f in fields() if applies(f, answers) and f["type"] != "derived"}
    payload = {k: v for k, v in answers.items() if (k in applicable or k == "a1_age") and not _empty(v)}
    try:
        record_model().model_validate(payload)
    except ValidationError as e:
        for err in e.errors():
            issues.append(_issue_from_error(str(err["loc"][0]), err))
    seen = {i.field_id for i in issues}
    for fid in applicable:
        if by_id[fid].get("required") and _empty(answers.get(fid)) and fid not in seen:
            issues.append(_issue_from_error(fid, {"type": "missing"}))
    issues.extend(cross_field_issues(answers))
    order = {f["id"]: i for i, f in enumerate(fields())}
    issues.sort(key=lambda i: order.get(i.field_id, 999))
    return issues
