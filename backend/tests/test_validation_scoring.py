from app.forms import applicable_fields, load_form
from app.forms import load_form
from app.scoring import compute, field_score


def waist_score(waist, sex):  # CBAC waist bands chosen by sex, now through the generic "bands_by" rule
    return field_score(load_form()["by_id"]["a4_waist"], {"a4_waist": waist, "sex": sex})
from app.validation import record_model, validate_field, validate_record, validate_value, warnings_for

from .conftest import full_female_answers


def codes(issues):
    return [(i.field_id, i.code) for i in issues]


# ---------------------------------------------------------------- validation
def test_model_is_built_from_form_json():
    model = record_model()
    form_ids = {f["id"] for f in load_form()["fields"]}
    assert set(model.model_fields) == form_ids


def test_age_hello_is_invalid():
    value, issues = validate_value("age", "hello")
    assert value is None
    assert codes(issues) == [("age", "invalid")]


def test_age_range():
    assert codes(validate_value("age", 111)[1]) == [("age", "out_of_range")]
    assert codes(validate_value("age", -1)[1]) == [("age", "out_of_range")]
    assert validate_value("age", "45") == (45, [])


def test_waist_range_and_phone_and_options():
    assert codes(validate_value("a4_waist", 300)[1]) == [("a4_waist", "out_of_range")]
    assert codes(validate_value("a4_waist", 39)[1]) == [("a4_waist", "out_of_range")]
    assert codes(validate_value("telephone", "98765")[1]) == [("telephone", "invalid")]
    assert validate_value("telephone", "9876543210") == ("9876543210", [])
    assert codes(validate_value("a2_tobacco", "weekly")[1]) == [("a2_tobacco", "invalid")]
    assert codes(validate_value("c_cooking_fuel", ["firewood", "petrol"])[1]) == [("c_cooking_fuel", "invalid")]


def test_aadhaar_must_be_12_digits_and_identifier_optional():
    assert validate_value("identifier", "234567890124") == ("234567890124", [])  # synthetic, valid check digit
    assert codes(validate_value("identifier", "123456789012")[1]) == [("identifier", "invalid")]  # Verhoeff fails
    assert codes(validate_value("identifier", "034567890124")[1]) == [("identifier", "invalid")]  # cannot start 0/1
    assert codes(validate_value("identifier", "12345678901")[1]) == [("identifier", "invalid")]
    assert validate_value("identifier", None) == (None, [])
    assert validate_value("identifier", "abc1234567")[0] == "ABC1234567"


def test_missing_required():
    assert codes(validate_value("name", "")[1]) == [("name", "missing")]
    issues = validate_record(full_female_answers(name=None))
    assert ("name", "missing") in codes(issues)


def test_complete_record_passes():
    assert validate_record(full_female_answers()) == []


def test_b2_only_for_female():
    male = full_female_answers(sex="M")  # still carries B2 answers -> contradiction
    assert any(c == "contradiction" and f.startswith("b2_") for f, c in codes(validate_record(male)))
    _, issues = validate_field("b2_breast_lump", "Y", {"sex": "M"})
    assert codes(issues) == [("b2_breast_lump", "contradiction")]


def test_b2_skip_logic_in_progress_count():
    female = applicable_fields({"sex": "F"})
    male = applicable_fields({"sex": "M"})
    assert len(female) - len(male) == 7
    assert not any(f["section"] == "B2" for f in male)
    male_ans = {k: v for k, v in full_female_answers(sex="M").items() if not k.startswith("b2_")}
    assert validate_record(male_ans) == []  # B2 not required for men


def test_waist_needs_sex_and_age_band_consistency():
    assert validate_field("a4_waist", 85, {}) == (85, [])  # accepted in any order...
    rec = full_female_answers(sex=None)
    assert ("a4_waist", "contradiction") in codes(validate_record(rec))  # ...but the full record needs sex
    assert ("a1_age", "contradiction") in codes(validate_record(full_female_answers(a1_age=0)))
    assert validate_record(full_female_answers(a1_age=2)) == []


def test_age_below_30_warns_not_blocks():
    ans = full_female_answers(age=25)
    assert validate_record(ans) == []
    assert [w.code for w in warnings_for(ans)] == ["outside_target"]


# ---------------------------------------------------------------- scoring
def test_waist_by_sex():
    assert waist_score(80, "F") == 0
    assert waist_score(81, "F") == 1
    assert waist_score(90, "F") == 1
    assert waist_score(91, "F") == 2
    assert waist_score(90, "M") == 0
    assert waist_score(95, "M") == 1
    assert waist_score(101, "M") == 2
    assert waist_score(95, None) is None


def test_age_bands():
    for age, score in [(30, 0), (39, 0), (40, 1), (49, 1), (50, 2), (80, 2)]:
        assert compute({"age": age})["items"]["a1_age"] == score


def test_threshold_is_strictly_greater_than_4():
    four = full_female_answers(age=52, a2_tobacco="daily")  # 2 + 2 = 4
    assert compute(four)["total"] == 4 and not compute(four)["high_risk"]
    five = full_female_answers(age=52, a2_tobacco="daily", a3_alcohol="Y")  # 5
    assert compute(five)["total"] == 5 and compute(five)["high_risk"]
    assert "risk_high" in compute(five)["actions"]


def test_full_score():
    ans = full_female_answers(age=55, a2_tobacco="past_or_sometimes", a3_alcohol="Y", a4_waist=95,
                              a5_activity="lt150", a6_family_history="Y")
    r = compute(ans)
    assert r["items"] == {"a1_age": 2, "a2_tobacco": 1, "a3_alcohol": 1, "a5_activity": 1, "a6_family_history": 2,
                          "a4_waist": 2}
    assert r["total"] == 9


def test_referral_rules():
    assert compute(full_female_answers())["actions"] == []
    r = compute(full_female_answers(b1_fits="Y"))
    assert r["actions"] == ["refer_mo"]
    r = compute(full_female_answers(b1_cough_2wk="Y"))
    assert r["actions"] == ["refer_mo", "tb_sputum"]
    r = compute(full_female_answers(b1_family_tb="Y"))
    assert r["actions"] == ["refer_mo", "tb_tracing"]
    r = compute(full_female_answers(b2_breast_lump="Y"))
    assert r["actions"] == ["refer_mo"]
    # B2 'Yes' is ignored for a man (not applicable)
    assert compute(full_female_answers(sex="M", b2_breast_lump="Y"))["actions"] == []
