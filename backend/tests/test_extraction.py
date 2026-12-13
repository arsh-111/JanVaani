import pytest

from app.extraction import extract
from app.session import is_command, match_question


@pytest.mark.parametrize("text,expected", [
    ("हो", "Y"), ("होय", "Y"), ("हाँ", "Y"), ("हां जी", "Y"), ("yes", "Y"), ("आहे", "Y"), ("हो, खोकला आहे", "Y"),
    ("नाही", "N"), ("नहीं", "N"), ("no", "N"), ("खोकला नाही आहे", "N"), ("nahi", "N"),
])
def test_yes_no_synonyms_mr_hi_en(text, expected):
    r = extract("b1_cough_2wk", text)
    assert (r.status, r.value) == ("ok", expected)


def test_conflicting_yes_no_asks_clarification():
    r = extract("b1_cough_2wk", "हो नाही")
    assert r.status == "ambiguous" and set(r.candidates) == {"Y", "N"}


def test_weak_yes_is_amber_confidence():
    r = extract("b1_cough_2wk", "आहे")
    assert r.value == "Y" and 0.6 <= r.confidence < 0.8


@pytest.mark.parametrize("text,expected", [
    ("रोज गुटखा खाते", "daily"), ("daily", "daily"), ("रोज़ खैनी", "daily"), ("हर दिन बीड़ी", "daily"),
    ("कधीच नाही", "never"), ("never", "never"), ("कभी कभी", "past_or_sometimes"), ("पूर्वी खायचो", "past_or_sometimes"),
])
def test_tobacco(text, expected):
    r = extract("a2_tobacco", text)
    assert (r.status, r.value) == ("ok", expected)


def test_smokeless_product_without_frequency_is_clarified_not_guessed():
    r = extract("a2_tobacco", "गुटखा")
    assert r.status == "ambiguous"
    assert set(r.candidates) == {"past_or_sometimes", "daily"}
    assert r.meta["product"] == ["smokeless"]


@pytest.mark.parametrize("text,expected", [
    ("मी ४५ वर्षांची आहे", 45), ("45", 45), ("पंचेचाळीस", 45), ("पैंतालीस साल", 45), ("forty five", 45),
    ("I am 62 years old", 62),
])
def test_age_numbers(text, expected):
    r = extract("age", text)
    assert (r.status, r.value) == ("ok", expected)


def test_age_hello_extracts_nothing():
    assert extract("age", "hello").status == "none"


def test_waist_inches_converted():
    r = extract("a4_waist", "34 इंच")
    assert r.value == pytest.approx(86.4)


def test_phone_spoken_digits():
    assert extract("telephone", "नऊ आठ सात सहा पाच चार तीन दोन एक शून्य").value == "9876543210"
    assert extract("telephone", "98765 double four 3210").value == "9876544" + "3210"


def test_sex_and_multi_and_text():
    assert extract("sex", "मी स्त्री आहे").value == "F"
    assert extract("sex", "पुरुष").value == "M"
    assert extract("c_cooking_fuel", "लाकूड आणि गॅस").value == ["firewood", "lpg"]
    assert extract("c_occupational", "नाही").value == ["none"]
    assert extract("name", "माझं नाव सुनीता पाटील आहे").value == "सुनीता पाटील"
    assert extract("name", "my name is Ravi Kumar").value == "Ravi Kumar"


def test_activity_minutes():
    assert extract("a5_activity", "रोज ३० मिनिटे चालते").value == "ge150"  # 210 min/week
    assert extract("a5_activity", "आठवड्यात 60 मिनिटे").value == "lt150"


def test_optional_identifier_skip():
    assert extract("identifier", "नाही").status == "skipped"
    assert extract("identifier", "1234 5678 9012").value == "123456789012"


def test_commands_and_question_detection():
    assert is_command("पुढचा", "next") and is_command("अगला", "next") and is_command("next", "next")
    assert not is_command("नाही", "next")
    fid, ratio = match_question("तुम्हाला रात्री घाम येतो का?")
    assert fid == "b1_night_sweats" and ratio > 0.9
    fid, ratio = match_question("Do you have night sweats")
    assert fid == "b1_night_sweats"


@pytest.mark.parametrize("text,expected", [
    ("14 LPA", 1400000), ("14LPA", 1400000), ("14 lakhs", 1400000), ("१४ लाख रुपये", 1400000), ("चौदा लाख", 1400000),
    ("fourteen lakh", 1400000), ("1.5 crore", 15000000), ("14 lakh 50 thousand", 1450000), ("50 हज़ार", 50000),
    ("14,00,000", 1400000), ("14", 14),
])
def test_amount_words_scale_the_number(text, expected):
    from app.textnorm import parse_numbers

    assert parse_numbers(text) == [expected]


def test_amount_words_leave_other_numbers_alone():
    from app.textnorm import parse_numbers

    assert parse_numbers("120/80") == [120, 80] and parse_numbers("5 feet 4 inch") == [5, 4]
