"""Person names: keep only the name, never the sentence around it, never an ASHA prompt. Cases are the real values
the supervisor list showed before the fix."""
import pytest

from app.extraction import CONF_TEXT, CONF_WEAK, extract


@pytest.mark.parametrize("said,name", [
    ("मेरा पूरा हर्षल शिवाजी शिरके", "हर्षल शिवाजी शिरके"),
    ("माझं पूर्ण Harshal Shivaji Shirke", "Harshal Shivaji Shirke"),
    ("माझं पूर्ण नाव Harshal Shivaji Shirke आहे", "Harshal Shivaji Shirke"),
    ("माझं नाव सुनीता पाटील आहे", "सुनीता पाटील"),
    ("मी रेखा जाधव", "रेखा जाधव"),
    ("मेरा नाम सुनीता है", "सुनीता"),
    ("जी, मेरा पूरा नाम कमला देवी है।", "कमला देवी"),
    ("My name is Sunita Patil", "Sunita Patil"),
    ("okay, my full name is rekha jadhav", "Rekha Jadhav"),
    ("mazha naav Sunita aahe", "Sunita"),
])
def test_only_the_name_is_kept(said, name):
    ex = extract("name", said)
    assert (ex.status, ex.value, ex.confidence) == ("ok", name, CONF_TEXT)


@pytest.mark.parametrize("said", [
    "आता सुरू करूया",  # "let's start now" (the ASHA)
    "नमस्कार मी आशा ताई तुमचं काय",  # the ASHA's greeting
    "तुमचे पूर्ण नाव काय आहे?",  # the question itself
    "आपका पूरा नाम क्या है?",
    "What is your full name?",
    "52",
    "",
])
def test_asha_lines_and_non_names_are_never_stored(said):
    assert extract("name", said).status == "none"


def test_a_rambling_answer_is_kept_but_marked_needs_a_look():
    ex = extract("name", "तर यावर conversation दिसायला Harshal Shivaji Shirke")
    assert ex.status == "ok" and ex.confidence == CONF_WEAK and ex.meta["name_check"] == "unsure"


def test_other_name_fields_and_addresses():
    assert extract("asha_name", "माझं नाव सुनीता आहे").value == "सुनीता"
    assert extract("address", "माझा पत्ता शिवाजी नगर, पुणे आहे").value == "शिवाजी नगर पुणे"  # addresses keep their words
