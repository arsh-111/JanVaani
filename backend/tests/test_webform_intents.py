"""Conversational corrections: populate / correct / append / replace / clear / undo, decided by cue words in code."""
import asyncio

import pytest

from app import webform
from app.providers.mock import MockLLM

from .test_webform import FakeLLM

EXP = {"id": "f1", "label": "Years of experience", "type": "number"}


def run(transcript, fields, items=None):
    form = webform.WebFormIn(fields=fields, transcript=transcript)
    return asyncio.run(webform.extract_form(form, MockLLM() if items is None else FakeLLM(items)))


def ops(out):
    return [(r["op"], r["field_id"], r["value"]) for r in out["results"]]


@pytest.mark.parametrize("text,op", [
    ("My current location is Pune.", "populate"),
    ("Actually, my location is Mumbai.", "correct"),
    ("Also mention that I have worked with Docker.", "append"),
    ("Replace my expected salary with 12 LPA.", "replace"),
    ("Remove the answer to the notice period question.", "clear"),
    ("Undo the last change.", "undo"),
    ("नाही नाही, चार वर्षे.", "correct"),
    ("मेरी salary बदलो 15 LPA", "replace"),
    ("यह भी लिखो कि मुझे Docker आता है", "append"),
    ("नोटिस पीरियड का जवाब हटा दो", "clear"),
    ("मागचा बदल रद्द करा", "undo"),
    ("I want a career change because I love teaching.", "populate"),
    ("I also know Python.", "populate"),
])
def test_intent_cues_in_three_languages(text, op):
    assert {s.op for s in webform.spans(text)} == {op}


def test_the_example_self_correction_within_one_recording():
    said = ("My name is Ramesh Patil. I have three years of experience in machine learning. "
            "Actually, make that four years, including my research experience.")
    out = run(said, [{"id": "f0", "label": "Full name", "type": "text"}, EXP])
    assert ops(out) == [("populate", "f0", "Ramesh Patil"), ("populate", "f1", "4")]
    assert out["results"][1]["evidence"] == "Actually, make that four years"


def test_a_correction_may_omit_the_question_it_corrects():
    out = run("My experience is 3 years. Sorry, 4.", [EXP])
    assert ops(out) == [("populate", "f1", "4")]


def test_answered_fields_change_only_on_a_clear_command():
    loc = [{"id": "f0", "label": "Current location", "type": "text", "filled": True}]
    assert ops(run("My location is Mumbai.", loc)) == []
    assert ops(run("Actually, my location is Mumbai.", loc)) == [("correct", "f0", "Mumbai")]
    salary = [{"id": "f0", "label": "Expected salary", "type": "text", "filled": True}]
    assert ops(run("Replace my expected salary with 12 LPA.", salary)) == [("replace", "f0", "12 LPA")]
    assert ops(run("मेरी expected salary बदलो 15 LPA", salary)) == [("replace", "f0", "15 LPA")]
    assert ops(run("Actually change my experience to four years.", [{**EXP, "filled": True}])) == [("replace", "f1", "4")]


def test_clear_only_touches_an_answered_field():
    notice = {"id": "f0", "label": "Notice period", "type": "number"}
    said = "Remove the answer to the notice period question."
    assert ops(run(said, [{**notice, "filled": True}])) == [("clear", "f0", None)]
    assert ops(run(said, [notice])) == []


def test_append_adds_only_new_words_and_only_to_text_or_lists():
    skills = [{"id": "f0", "label": "Skills", "type": "textarea", "filled": True}]
    said = "Also mention that I have worked with Docker."
    out = run(said, skills, [{"field_id": "f0", "value": "I have worked with Docker.", "evidence": "I have worked with Docker"}])
    assert ops(out) == [("append", "f0", "I have worked with Docker.")]
    # the same words without a cue are just an answer, and an answered field keeps its value
    plain = run("I also know Docker.", skills, [{"field_id": "f0", "value": "I also know Docker", "evidence": "I also know Docker"}])
    assert ops(plain) == []
    # numbers cannot be appended to
    assert ops(run("Also add 2 years of experience.", [{**EXP, "filled": True}])) == []


def test_the_model_cannot_turn_an_answer_into_a_command():
    why = [{"id": "f0", "label": "Why this job?", "type": "textarea", "filled": True}]
    said = "I want a career change because I love teaching."
    out = run(said, why, [{"field_id": "f0", "value": "I want a career change because I love teaching.", "evidence": said}])
    assert ops(out) == []


def test_marathi_correction_mapped_by_the_ai():
    out = run("माझा अनुभव तीन वर्षे आहे. नाही नाही, चार वर्षे.", [{**EXP, "filled": True}],
              [{"field_id": "f1", "value": "4", "evidence": "चार वर्षे"}])
    assert ops(out) == [("correct", "f1", "4")]


def test_undo_is_an_ordered_step_with_the_other_changes():
    loc = {"id": "f0", "label": "Current location", "type": "text", "filled": True}
    out = run("Undo the last change. Actually, my location is Nashik.", [loc])
    assert ops(out) == [("undo", None, None), ("correct", "f0", "Nashik")]
    assert ops(run("मागचा बदल रद्द करा", [loc])) == [("undo", None, None)]


def test_two_answers_without_a_correction_cue_stay_unresolved():
    out = run("I have three years of experience. I have four years of experience.", [EXP])
    assert out["results"] == [] and out["ambiguous"] == ["f1"]


def live(phrase, fields, context="", items=None):
    form = webform.WebFormIn(fields=fields, transcript=phrase, context=context)
    return asyncio.run(webform.extract_form(form, MockLLM() if items is None else FakeLLM(items)))


def test_live_phrase_uses_the_previous_phrase_only_as_context():
    prev = "My experience is 3 years."
    # the previous phrase was already applied: the field is answered and nothing is filled again from it
    assert ops(live("I live in Pune.", [{**EXP, "filled": True}], context=prev)) == []
    # a short correction knows which question it corrects from the context
    assert ops(live("Sorry, 4.", [{**EXP, "filled": True}], context=prev)) == [("correct", "f1", "4")]
    assert ops(live("Actually, make that four years.", [{**EXP, "filled": True}], context=prev)) == [("correct", "f1", "4")]
    # repeating the same answer in the next phrase changes nothing
    assert ops(live("My experience is 3 years.", [{**EXP, "filled": True}], context=prev)) == []


def test_live_ai_answers_from_the_context_are_dropped():
    name = {"id": "f0", "label": "Full name", "type": "text"}
    out = live("I have 5 years of experience.", [name, EXP], context="My name is Ramesh Patil.",
               items=[{"field_id": "f0", "value": "Ramesh Patil", "evidence": "Ramesh Patil"}])
    assert ops(out) == [("populate", "f1", "5")]
