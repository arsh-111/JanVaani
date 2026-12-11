"""The extension on an application form with essay boxes: emails as said or typed, and long answers."""
import asyncio

import pytest

from app import webform
from app.burst import SEPARATOR

from .test_webform import FakeLLM

SUMMER = [
    {"id": "f0", "label": "Name", "type": "text"},
    {"id": "f1", "label": "Email", "type": "email"},
    {"id": "f2", "label": "Which simulation code, dataset or experimental setup from your studies could you use in a public "
                          "project with us? Link it, and say which part you wrote or ran yourself. (up to 80 words)",
     "type": "textarea"},
    {"id": "f3", "label": "Describe a result from your research that turned out to be wrong, and how you found out. "
                          "(up to 150 words)", "type": "textarea"},
    {"id": "f4", "label": "Name one simulation code or ML model you have used in your research. Describe one case where it "
                          "gives a wrong or misleading answer, and how you would notice. (up to 120 words)",
     "type": "textarea"},
]


class Counting(FakeLLM):
    calls = 0

    async def extract_webform(self, fields, text, lang):
        self.calls += 1
        return await super().extract_webform(fields, text, lang)


def run(transcript, context="", items=(), filled=()):
    fields = [{**f, "filled": f["id"] in filled} for f in SUMMER]
    llm = Counting(list(items))
    out = asyncio.run(webform.extract_form(webform.WebFormIn(fields=fields, transcript=transcript, context=context), llm))
    return {r["field_id"]: (r["op"], r["value"]) for r in out["results"]}, llm.calls


@pytest.mark.parametrize("said", ["my email is janedoe42 at the gmail dot com", "My email is janedoe42@gmail.com",
                                  "my email is janedoe42 at the rate gmail dot com."])
def test_email_said_or_typed(said):
    assert run(said)[0] == {"f1": ("populate", "janedoe42@gmail.com")}


def test_full_stops_inside_addresses_and_numbers_do_not_split_a_sentence():
    assert [p for p in SEPARATOR.split("Mail jane.doe@gmail.com or see site.org/apply, it is 3.5 km. Then") if p] == \
        ["Mail jane.doe@gmail.com or see site.org/apply", " it is 3.5 km", " Then"]


def test_name_is_not_taken_by_an_essay_that_starts_with_name():
    assert run("My name is Jane Doe and my email is jane.doe@gmail.com.")[0] == {
        "f0": ("populate", "Jane Doe"), "f1": ("populate", "jane.doe@gmail.com")}


def test_a_named_question_gets_everything_said_until_the_next_field():
    got, calls = run("For the second question, I found that my mesh was too coarse. I refined it and the error went "
                     "away. My email is a@b.co")
    assert got == {"f3": ("populate", "I found that my mesh was too coarse. I refined it and the error went away"),
                   "f1": ("populate", "a@b.co")}
    assert calls == 0  # the rules answered every clause: no waiting for the AI


def test_question_number_is_not_part_of_the_answer():
    got, _ = run("Question 1: I would use my OpenFOAM pipe flow case. I wrote the mesh script myself.")
    assert got == {"f2": ("populate", "I would use my OpenFOAM pipe flow case. I wrote the mesh script myself")}


def test_an_unclear_question_is_left_to_the_ai_never_guessed():
    # "simulation" is in the first and third questions
    got, calls = run("For the simulation question, I would use my OpenFOAM case.")
    assert got == {} and calls == 1


def test_a_long_answer_carries_on_into_the_next_phrase():
    got, _ = run("Then I compared it with the experiment.", context="For the third question, k epsilon overpredicts.",
                 filled={"f4"})
    assert got == {"f4": ("append", "Then I compared it with the experiment")}


def test_ai_essay_evidence_may_run_over_several_sentences():
    said = "For the simulation question, I would use my OpenFOAM case. I wrote the mesh script."
    got, _ = run(said, items=[{"field_id": "f2", "value": "I would use my OpenFOAM case. I wrote the mesh script.",
                               "evidence": "I would use my OpenFOAM case. I wrote the mesh script."}])
    assert got == {"f2": ("populate", "I would use my OpenFOAM case. I wrote the mesh script.")}
