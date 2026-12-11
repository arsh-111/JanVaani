"""Pydantic v2 validation built dynamically from the form JSON.

Per-field types/ranges come from a model generated with `create_model`; cross-field rules come from the form
definition too: an answer to a question whose `applies_if` is false, a banded answer whose deciding answer
(`bands_by`) is missing, and a derived value that does not match its source.
"""
from __future__ import annotations

import re
from datetime import date
from functools import lru_cache
from typing import Annotated, Any, Literal, Optional

from pydantic import (AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter,
                      ValidationError, create_model)

from .forms import (COMPUTED, FormSpec, applies, apply_rules, condition_fields, condition_met, current_form, derived_value,
                    describe_condition, get_form)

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
    phrase: str | None = None


# Verhoeff check digit (the scheme Aadhaar numbers use): catches every single-digit error and adjacent swap.
_VD = [[0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 2, 3, 4, 0, 6, 7, 8, 9, 5], [2, 3, 4, 0, 1, 7, 8, 9, 5, 6],
       [3, 4, 0, 1, 2, 8, 9, 5, 6, 7], [4, 0, 1, 2, 3, 9, 5, 6, 7, 8], [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
       [6, 5, 9, 8, 7, 1, 0, 4, 3, 2], [7, 6, 5, 9, 8, 2, 1, 0, 4, 3], [8, 7, 6, 5, 9, 3, 2, 1, 0, 4],
       [9, 8, 7, 6, 5, 4, 3, 2, 1, 0]]
_VP = [[0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 5, 7, 6, 2, 8, 3, 0, 9, 4]]
for _i in range(2, 8):
    _VP.append([_VP[1][_VP[_i - 1][j]] for j in range(10)])


def verhoeff_ok(digits: str) -> bool:
    c = 0
    for i, d in enumerate(reversed(digits)):
        c = _VD[c][_VP[i % 8][int(d)]]
    return c == 0


def _check_identifier(v: str) -> str:
    v = v.strip().upper().replace(" ", "").replace("-", "")
    if v.isdigit():
        if len(v) != 12:
            raise ValueError("Aadhaar must be exactly 12 digits")
        if v[0] in "01" or not verhoeff_ok(v):
            raise ValueError("this is not a valid Aadhaar number (check digit does not match); please check it")
        return v
    if re.fullmatch(r"[A-Z]{3}\d{7}", v):
        return v
    if re.fullmatch(r"[A-Z0-9]{6,20}", v) and not v.isalpha():
        return v
    raise ValueError("Identifier must be a 12-digit Aadhaar, a voter ID like ABC1234567, or a UID")


def _check_abha_number(v: str) -> str:
    d = re.sub(r"[\s-]", "", str(v))
    if not re.fullmatch(r"\d{14}", d):
        raise ValueError("ABHA number must be 14 digits (like 12-3456-7890-1234)")
    return f"{d[:2]}-{d[2:6]}-{d[6:10]}-{d[10:]}"


ABHA_ADDRESS = r"^[a-z0-9][a-z0-9._]{2,31}@(abdm|sbx)$"  # sbx: the ABDM sandbox
LGD_CODE = r"^(?!0+$)\d{1,8}$"  # Local Government Directory codes are numeric (a village code has 6 digits)
HFR_ID = r"^IN\d{8,12}$"  # Health Facility Registry ids look like IN2710000123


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
    if t == "pincode":
        return Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[1-9]\d{5}$")]
    if t == "email":
        return Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, max_length=254,
                                                pattern=r"^[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}$")]
    if t == "date":
        return date
    if t == "identifier":
        return Annotated[str, AfterValidator(_check_identifier)]
    if t == "abha_number":
        return Annotated[str, AfterValidator(_check_abha_number)]
    if t == "abha_address":
        return Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, pattern=ABHA_ADDRESS)]
    if t == "lgd_code":
        return Annotated[str, StringConstraints(strip_whitespace=True, pattern=LGD_CODE)]
    if t == "hfr_id":
        return Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=HFR_ID)]
    if t in ("derived", "auto"):
        return int
    raise ValueError(f"unknown field type {t}")


def record_model(form: FormSpec | None = None) -> type[BaseModel]:
    """The record model, generated from the form read from the official PDF. Every field is Optional; required-ness
    is applied separately because it depends on applies_if (a conditional question is required only when it applies)."""
    return _record_model(current_form(form).key)


@lru_cache(maxsize=16)
def _record_model(key: str) -> type[BaseModel]:
    defs = {f["id"]: (Optional[_annotation(f)], None) for f in get_form(key)["fields"]}
    return create_model("FormRecord", __config__=ConfigDict(extra="ignore"), **defs)  # type: ignore[call-overload]


def _field_adapter(form: FormSpec, field_id: str) -> TypeAdapter:
    return _adapter(form.key, field_id)


@lru_cache(maxsize=1024)
def _adapter(key: str, field_id: str) -> TypeAdapter:
    return TypeAdapter(_annotation(get_form(key)["by_id"][field_id]))


_PATTERN_HELP = {"abha_address": "an ABHA address like name@abdm", "lgd_code": "a numeric LGD code",
                 "hfr_id": "a facility id like IN2710000123"}
_RANGE_ERRORS = {"greater_than", "greater_than_equal", "less_than", "less_than_equal", "too_short", "too_long",
                 "string_too_short", "string_too_long"}


def _issue_from_error(form: FormSpec, field_id: str, err: dict[str, Any]) -> ValidationIssue:
    etype = err.get("type", "")
    f = form["by_id"][field_id]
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
    if etype == "string_pattern_mismatch" and f["type"] in _PATTERN_HELP:
        return ValidationIssue(field_id=field_id, code="invalid", message=f"{label} must be {_PATTERN_HELP[f['type']]}",
                               detail=_PATTERN_HELP[f["type"]])
    if etype == "string_pattern_mismatch" and f["type"] == "pincode":
        return ValidationIssue(field_id=field_id, code="invalid", message=f"{label} must be a 6-digit PIN code",
                               detail="6 digits")
    if etype == "string_pattern_mismatch" and f["type"] == "email":
        return ValidationIssue(field_id=field_id, code="invalid", message=f"{label} must be an email address",
                               detail="name@example.com")
    msg = str(err.get("msg", "invalid value")).removeprefix("Value error, ")
    return ValidationIssue(field_id=field_id, code="invalid", message=f"{label}: {msg}")


def _empty(value: Any) -> bool:
    return value is None or value == "" or value == []


def validate_value(field_id: str, value: Any, *, form: FormSpec | None = None) -> tuple[Any, list[ValidationIssue]]:
    """Type/range/membership check for a single field. Returns (coerced_value, issues)."""
    form = current_form(form)
    f = form["by_id"][field_id]
    if _empty(value):
        return None, ([_issue_from_error(form, field_id, {"type": "missing"})] if f.get("required") else [])
    try:
        coerced = _field_adapter(form, field_id).validate_python(value)
    except ValidationError as e:
        return None, [_issue_from_error(form, field_id, e.errors()[0])]
    if isinstance(coerced, date):
        coerced = coerced.isoformat()
    if isinstance(coerced, float) and coerced.is_integer():
        coerced = int(coerced)
    return coerced, []


def apply_field_effects(field_id: str, answers: dict[str, Any], meta: dict[str, Any], *,
                        form: FormSpec | None = None) -> tuple[str, ...]:
    """After storing a validated answer: the form's rules (derived scores, answers whose condition no longer holds).
    Returns the fields cleared. `field_id` is kept for callers; the rules look at the whole record."""
    return tuple(apply_rules(answers, meta, form=current_form(form)))


def cross_field_issues(answers: dict[str, Any], only: str | None = None, *,
                       form: FormSpec | None = None) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    form = current_form(form)
    by_id = form["by_id"]
    for f in form["fields"]:
        fid, val = f["id"], answers.get(f["id"])
        if _empty(val):
            continue
        cond = f.get("applies_if")  # answered although its condition is false (e.g. women-only question, sex male)
        if cond and all(not _empty(answers.get(c)) for c in condition_fields(cond)) and not condition_met(cond, answers):
            issues.append(ValidationIssue(field_id=fid, code="contradiction",
                                          message=f"{f['label']['en']}: applies only when {describe_condition(cond, by_id=by_id)}",
                                          detail="condition not met"))
        by = f.get("bands_by")  # banded score decided by another answer; checked on the whole record only: in Listen
        # mode questions come in any order, so e.g. a waist answered before sex is accepted now and scored later
        if by and only is None and _empty(answers.get(by["field"])):
            src = by_id.get(by["field"], {}).get("label", {}).get("en", by["field"])
            issues.append(ValidationIssue(field_id=fid, code="contradiction",
                                          message=f"{f['label']['en']}: score depends on {src}, which is not recorded yet",
                                          detail=f"{by['field']} missing"))
        if f["type"] == "derived" and not _empty(answers.get(f.get("derived_from", ""))) \
                and val != derived_value(f, answers):
            src = by_id.get(f["derived_from"], {}).get("label", {}).get("en", f["derived_from"])
            issues.append(ValidationIssue(field_id=fid, code="contradiction",
                                          message=f"{f['label']['en']} does not match the recorded {src}",
                                          detail=f"{f['derived_from']} {answers[f['derived_from']]}"))
    if only:
        issues = [i for i in issues if i.field_id == only]
    return issues


def warnings_for(answers: dict[str, Any], *, form: FormSpec | None = None) -> list[ValidationWarning]:
    """Non-blocking notes declared on a field: validation.warn_below (e.g. CBAC: age below 30 is outside the target
    group). `warn_text` is the English message; `warn_phrase` names the spoken phrase in the i18n files."""
    out = []
    for f in current_form(form)["fields"]:
        v, rule = answers.get(f["id"]), f.get("validation", {})
        if "warn_below" in rule and isinstance(v, (int, float)) and not isinstance(v, bool) and v < rule["warn_below"]:
            out.append(ValidationWarning(field_id=f["id"], code="outside_target", phrase=rule.get("warn_phrase"),
                                         message=rule.get("warn_text") or
                                         f"{f['label']['en']} below {rule['warn_below']}: outside the target group. Not blocking."))
    return out


def validate_field(field_id: str, value: Any, answers: dict[str, Any], *,
                   form: FormSpec | None = None) -> tuple[Any, list[ValidationIssue]]:
    form = current_form(form)
    coerced, issues = validate_value(field_id, value, form=form)
    if issues:
        return None, issues
    trial = {**answers, field_id: coerced}
    return coerced, cross_field_issues(trial, only=field_id, form=form)


def validate_record(answers: dict[str, Any], *, form: FormSpec | None = None) -> list[ValidationIssue]:
    """Full-record validation (before review, on PATCH and on submit)."""
    form = current_form(form)
    by_id = form["by_id"]
    issues: list[ValidationIssue] = []
    applicable = {f["id"] for f in form["fields"] if applies(f, answers) and f["type"] not in COMPUTED}
    derived = {f["id"] for f in form["fields"] if f["type"] in COMPUTED}
    payload = {k: v for k, v in answers.items() if (k in applicable or k in derived) and not _empty(v)}
    try:
        record_model(form).model_validate(payload)
    except ValidationError as e:
        for err in e.errors():
            issues.append(_issue_from_error(form, str(err["loc"][0]), err))
    seen = {i.field_id for i in issues}
    for fid in applicable:
        if by_id[fid].get("required") and _empty(answers.get(fid)) and fid not in seen:
            issues.append(_issue_from_error(form, fid, {"type": "missing"}))
    issues.extend(cross_field_issues(answers, form=form))
    order = {f["id"]: i for i, f in enumerate(form["fields"])}
    issues.sort(key=lambda i: order.get(i.field_id, 999))
    return issues
