import pytest

from app.burst import BurstSpan, plan_burst, resolve_burst, split_clauses


MARATHI = "माझं नाव रमेश पाटील, वय ५४, पुरुष, आणि हो रोज विडी ओढतो पण दारू नाही पीत"
MESSY_NAME = "My name is Kavita Pawar listen, age 52, female"


def resolve(text, pointer=None, *, answers=None, meta=None, confidence=0.96, spans=()):
    answers = {} if answers is None else answers
    meta = {} if meta is None else meta
    plan = plan_burst(text, pointer=pointer, answers=answers, meta=meta)
    assert plan is not None
    return resolve_burst(plan, answers=answers, meta=meta, confidence=confidence, spans=list(spans))


def values(result):
    return {answer.field_id: answer.value for answer in result.accepted}


@pytest.mark.parametrize("text,expected", [
    (f"  {MARATHI}  ", ["माझं नाव रमेश पाटील", "वय ५४", "पुरुष", "हो रोज विडी ओढतो", "दारू नाही पीत"]),
    ("माझं नाव रमेश पाटील वय ५४", ["माझं नाव रमेश पाटील", "वय ५४"]),
    ("My name is Kavita Pawar I am 52 years old", ["My name is Kavita Pawar", "I am 52 years old"]),
    ("मेरी age 52 years है, mobile number 98765, 43210", ["मेरी age 52 years है", "mobile number 98765, 43210"]),
    ("I live in House 12, near the temple and the lake, my age is fifty two",
     ["I live in House 12, near the temple and the lake", "my age is fifty two"]),
    ("माझं पूर्ण नाव Harshal आहे, Harshal Shivaji Shirke. वय ५२",
     ["माझं पूर्ण नाव Harshal आहे, Harshal Shivaji Shirke", "वय ५२"]),
    ("firewood आणि गॅस, age 52", ["firewood आणि गॅस", "age 52"]),
    ("Achha ji listen, my name is Kavita Pawar okay", ["Achha ji listen, my name is Kavita Pawar okay"]),
    ("waist 88.5 cm; age 52", ["waist 88.5 cm", "age 52"]),
])
def test_split_clauses_preserves_raw_value_spans(text, expected):
    clauses = split_clauses(text)
    assert [clause.text for clause in clauses] == expected
    assert [text[clause.start:clause.end] for clause in clauses] == expected
    assert all(left.end <= right.start for left, right in zip(clauses, clauses[1:]))


@pytest.mark.parametrize("text,pointer", [
    ("My name is Kavita Pawar", "name"),
    ("Achha ji listen, my name is Kavita Pawar okay", "name"),
    ("firewood आणि गॅस", "c_cooking_fuel"),
    ("Age 52, age 52", None),
    ("okay, जी, female", "name"),
    ("52, female", None),
    ("yes", "health_insurance_scheme"),
    ("52", "age"),
    ("no", None),
    ("I am female, my wife is 52 years old", None),
    ("My child's age is 52, female", None),
    ("my age is 52, height 170 cm", None),
    ("my age is 52, the table is 88 cm", None),
    ("My ASHA worker's name is Geeta Rao, age 52", None),
])
def test_single_field_and_unowned_values_do_not_enter_burst(text, pointer):
    assert plan_burst(text, pointer=pointer, answers={}, meta={}) is None


@pytest.mark.parametrize("text,pointer,expected", [
    ("मेरा नाम सीमा पाटिल है, उम्र बावन साल, महिला", None, {"name": "सीमा पाटिल", "age": 52, "sex": "F"}),
    ("माझं नाव रमेश पाटील वय ५४", "name", {"name": "रमेश पाटील", "age": 54}),
    ("मेरी age 52 years है, mobile number 98765 43210", None, {"age": 52, "telephone": "9876543210"}),
    ("age 52, aadhaar 1234 5678 9012", None, {"age": 52, "identifier": "123456789012"}),
    ("52, female", "age", {"age": 52, "sex": "F"}),
    ("female, 52", "age", {"sex": "F", "age": 52}),
    ("yes, female", "health_insurance_scheme", {"health_insurance_scheme": "Y", "sex": "F"}),
    ("वय ५२, मला शुगर आहे, पुरुष", None, {"age": 52, "sex": "M"}),
    ("वय ५२, हो वडिलांना बीपी आहे", None, {"age": 52, "a6_family_history": "Y"}),
    ("Age 52, I have a cough, I drink alcohol", None, {"age": 52}),
    ("Age 52, yes, I drink alcohol, female", None, {"age": 52, "sex": "F"}),
    ("Age 52, I don't drink alcohol daily, female", None, {"age": 52, "a3_alcohol": "N", "sex": "F"}),
    ("Age 52, I don’t drink alcohol daily, female", None, {"age": 52, "a3_alcohol": "N", "sex": "F"}),
    ("Age 52, I have a cough for 3 weeks", None, {"age": 52, "b1_cough_2wk": "Y"}),
    ("Age 52, I have a cough for 3 days", None, {"age": 52, "b1_cough_2wk": "N"}),
    ("I have a cough for three years, female", None, {"b1_cough_2wk": "Y", "sex": "F"}),
    ("I have a cough for less than three weeks, female", None, {"sex": "F"}),
    ("age 52, I don't have diabetes, my brother has diabetes", None, {"age": 52, "a6_family_history": "Y"}),
    ("age 52, I have a brother, diabetes, female", None, {"age": 52, "sex": "F"}),
    ("I live in House 12, near the temple and the lake, my age is 52", None,
     {"address": "House 12 near the temple and the lake", "age": 52}),
    ("Age 52, I cook with firewood आणि गॅस", None, {"age": 52, "c_cooking_fuel": ["firewood", "lpg"]}),
    ("Age 52, exposed to dust at work", None, {"age": 52, "c_occupational": ["industry"]}),
    ("Age 52, I walk 30 minutes daily", None, {"age": 52, "a5_activity": "ge150"}),
    ("Age 52, I walk daily", None, {"age": 52}),
    ("Age 52, tobacco", None, {"age": 52}),
    ("age 52, 88.5 cm", None, {"age": 52, "a4_waist": 88.5}),
    ("age 52, 170 cm tall, waist 88 cm", None, {"age": 52, "a4_waist": 88}),
    ("Age 52, waist 88 cm, I don't smoke daily", None, {"age": 52, "a4_waist": 88}),
    ("My name is Ravi Kumar, my wife is female, my age 52", None, {"name": "Ravi Kumar", "age": 52}),
    ("age 52, Address: House 12, Shivapur", None, {"age": 52, "address": "House 12 Shivapur"}),
    ("Village is Shivapur, age 52", "village", {"village": "Shivapur", "age": 52}),
    ("Nameplate details, female, age 52", "name", {"sex": "F", "age": 52}),
])
def test_evidence_belongs_to_its_field(text, pointer, expected):
    result = resolve(text, pointer)
    assert values(result) == expected
    assert all(answer.clause.text == text[answer.clause.start:answer.clause.end] for answer in result.accepted)


def test_marathi_demo_selects_five_in_order_and_computes_age_and_score():
    result = resolve(MARATHI, "name")
    assert list(values(result).items()) == [
        ("name", "रमेश पाटील"), ("age", 54), ("sex", "M"), ("a2_tobacco", "daily"), ("a3_alcohol", "N"),
    ]
    assert result.derived_answers == {"a1_age": 2}
    assert result.score["total"] == 4
    assert result.pointer_outcome.kind == "accepted"
    assert result.accepted[-1].clause.text == "दारू नाही पीत"
    assert all(answer.method == "rule" and 0.6 <= answer.confidence <= 0.96 for answer in result.accepted)


@pytest.mark.parametrize("text", ["52 years, female, waist 88 cm", "waist 88 cm, 52 years, female"])
def test_sex_precedes_waist_regardless_of_utterance_order(text):
    result = resolve(text)
    accepted = values(result)
    assert accepted == {"age": 52, "sex": "F", "a4_waist": 88}
    assert list(accepted).index("sex") < list(accepted).index("a4_waist")
    assert result.derived_answers == {"a1_age": 2}
    assert result.score["items"]["a4_waist"] == 1


@pytest.mark.parametrize("text", ["No breast lump, age 52, female", "female, age 52, No breast lump"])
def test_b2_is_discovered_before_or_after_sex_and_validated_against_staged_state(text):
    accepted = values(resolve(text))
    assert accepted == {"sex": "F", "b2_breast_lump": "N", "age": 52}
    assert list(accepted).index("sex") < list(accepted).index("b2_breast_lump")


@pytest.mark.parametrize("suffix,expected", [("", {"age": 52}), (", male", {"age": 52, "sex": "M"})])
def test_b2_stays_open_without_applicable_sex(suffix, expected):
    assert values(resolve(f"No breast lump, age 52{suffix}")) == expected


def test_non_female_sex_clears_existing_b2_answers_and_metadata_without_mutating_inputs():
    answers = {"b2_breast_lump": "Y"}
    meta = {"b2_nipple_discharge": {"status": "needs_review"}}
    result = resolve("Age 52, male", answers=answers, meta=meta)
    assert result.cleared_fields == ("b2_breast_lump", "b2_nipple_discharge")
    assert result.score["symptom_yes"] == []
    assert answers == {"b2_breast_lump": "Y"}
    assert meta == {"b2_nipple_discharge": {"status": "needs_review"}}


@pytest.mark.parametrize("status", [
    "ok", "manual", "prefilled", "skipped", "edited", "reviewed", "needs_review", "manual_pending", "skipped_by_worker",
])
def test_protected_fields_count_as_attempts_and_cannot_be_overwritten(status):
    result = resolve("Age 52, female", "age", meta={"age": {"status": status}})
    assert values(result) == {"sex": "F"}
    assert result.pointer_outcome.kind == "untouched"


def test_older_answers_and_replayed_answers_are_ineligible():
    result = resolve("Age 52, male", "age", answers={"age": 48, "sex": "F"})
    assert result.accepted == ()
    assert result.derived_answers == {}
    assert result.pointer_outcome.kind == "untouched"
    assert result.score["items"]["a1_age"] == 1


@pytest.mark.parametrize("pointer,outcome", [("age", "reask"), ("identifier", "untouched")])
def test_invalid_age_leaves_valid_siblings_available(pointer, outcome):
    result = resolve("Age 140, female, waist 88 cm", pointer)
    assert values(result) == {"sex": "F", "a4_waist": 88}
    assert result.pointer_outcome.kind == outcome
    if outcome == "reask":
        assert result.pointer_outcome.issue.code == "out_of_range"


@pytest.mark.parametrize("text", ["Age 52 or 54, female", "Age 52 or fifty four, female", "Age 52, female, age 54"])
def test_conflicting_age_clarifies_an_attempted_pointer_and_cannot_be_resolved_by_a_span(text):
    result = resolve(text, "age", spans=[BurstSpan("age", "52")])
    assert values(result) == {"sex": "F"}
    assert result.pointer_outcome.kind == "clarify"
    assert set(result.pointer_outcome.candidates) == {52, 54}
    assert resolve(text, "name").pointer_outcome.kind == "untouched"


@pytest.mark.parametrize("text,pointer", [
    ("My name is Kavita Pawar, my name is Sona Rao, female", "name"),
    ("My name is Kavita Pawar or Sona Rao, female", "name"),
    ("mobile 9876543210, mobile 9123456780, female", "telephone"),
    ("I drink alcohol daily but I never drink alcohol, female", "a3_alcohol"),
])
def test_conflicting_clauses_for_one_field_cannot_be_saved(text, pointer):
    result = resolve(text, pointer)
    assert values(result) == {"sex": "F"}
    assert result.pointer_outcome.kind == "clarify"


def test_cap_reserves_pointer_and_its_dependencies_then_fills_in_utterance_order():
    text = "My name is Kavita Pawar, age 52, mobile 9876543210, waist 88 cm, I drink alcohol daily, female, No breast lump"
    unprompted = resolve(text)
    assert list(values(unprompted)) == ["name", "age", "telephone", "a4_waist", "a3_alcohol"]
    assert unprompted.score["items"]["a4_waist"] is None
    result = resolve(text, "b2_breast_lump")
    assert list(values(result)) == ["name", "age", "telephone", "sex", "b2_breast_lump"]
    assert result.pointer_outcome.kind == "accepted"
    assert result.score["items"]["a4_waist"] is None


def test_cap_uses_valid_fields_after_a_rejected_earlier_field():
    text = "My name is Kavita Pawar, age 140, mobile 9876543210, female, waist 88 cm, I drink alcohol daily"
    result = resolve(text, "age")
    assert list(values(result)) == ["name", "telephone", "sex", "a4_waist", "a3_alcohol"]
    assert result.pointer_outcome.kind == "reask"


def test_unresolved_candidates_require_eligible_clause_local_evidence():
    assert plan_burst(MESSY_NAME, pointer="name", answers={}, meta={}).unresolved == ("name",)
    assert plan_burst(MESSY_NAME, pointer="name", answers={"name": "Old Name"}, meta={}).unresolved == ()
    text = "Age 52, I have a cough, I drink alcohol, female"
    assert plan_burst(text, pointer="age", answers={}, meta={}).unresolved == ()


@pytest.mark.parametrize("spans", [
    [],
    [BurstSpan("name", "Kavita Patil")],
    [BurstSpan("name", "female")],
    [BurstSpan("name", "My name")],
    [BurstSpan("name", "Kavita Pawar"), BurstSpan("name", "Kavita Pawar")],
    [BurstSpan("telephone", "52")],
])
def test_bad_provider_spans_leave_rule_siblings_available(spans):
    result = resolve(MESSY_NAME, "name", spans=spans)
    assert values(result) == {"age": 52, "sex": "F"}
    assert result.pointer_outcome.kind == "reask"


def test_verified_span_resolves_name_with_its_own_clause_and_confidence():
    result = resolve(MESSY_NAME, "name", spans=[BurstSpan("name", "Kavita Pawar")], confidence=0.88)
    assert values(result) == {"name": "Kavita Pawar", "age": 52, "sex": "F"}
    assert result.accepted[0].clause.text == "My name is Kavita Pawar listen"
    assert result.accepted[0].method == "ai"
    assert result.accepted[0].confidence == 0.88


def test_recheck_eligibility_at_resolution_and_reject_low_confidence():
    plan = plan_burst(MESSY_NAME, pointer="name", answers={}, meta={})
    spans = [BurstSpan("name", "Kavita Pawar")]
    result = resolve_burst(plan, answers={"name": "Worker Edit"}, meta={}, confidence=0.96, spans=spans)
    assert values(result) == {"age": 52, "sex": "F"}
    assert result.pointer_outcome.kind == "untouched"
    result = resolve_burst(plan, answers={}, meta={}, confidence=0.59, spans=spans)
    assert result.accepted == ()
    assert result.pointer_outcome.kind == "low_confidence"


def test_explicit_skip_is_a_pointer_outcome_with_valid_siblings():
    result = resolve("No, age 52", "identifier")
    assert values(result) == {"age": 52}
    assert result.pointer_outcome.kind == "skipped"
