"""Yes / No questions: understand how people actually refuse or agree, so a clear "no" is never asked again."""
import json

import pytest

from app import burst, extraction

from .test_integration import client, login, read_until  # noqa: F401  (fixture re-use)
from .test_manual_mode import say

FIELD = "b1_cough_2wk"  # "Coughing more than 2 weeks"


@pytest.mark.parametrize("said", [
    "I don't have a cough", "I don’t have a cough", "I don't", "he doesn't cough", "I don't think so", "nothing",
    "nothing like that", "na na", "नाही हो", "नसतो", "नाहीये", "नव्हतं", "नहीं जी", "no", "नाही", "बिल्कुल नहीं",
])
def test_a_refusal_without_the_word_no_is_no(said):
    e = extraction.extract(FIELD, said)
    assert (e.status, e.value) == ("ok", "N") and e.confidence >= 0.80  # green: no re-ask


@pytest.mark.parametrize("said", ["yes", "I do", "of course", "हो", "हो ना", "हां है"])
def test_agreeing_is_yes(said):
    assert (extraction.extract(FIELD, said).status, extraction.extract(FIELD, said).value) == ("ok", "Y")


@pytest.mark.parametrize("said", ["माहीत नाही", "पता नहीं", "I don't know", "I am not sure"])
def test_dont_know_is_not_no(said):
    assert extraction.extract(FIELD, said).status == "skipped"  # goes to review, never stored as "No"


def test_a_tag_word_is_not_a_no():
    assert extraction.extract(FIELD, "आहे ना").value == "Y"  # "it is, isn't it"
    assert extraction.extract(FIELD, "ना").value == "N"


def test_mixed_answers_are_clarified_not_guessed():
    assert extraction.extract(FIELD, "हो नाही").status == "ambiguous"


def test_cant_is_left_alone_because_it_can_mean_yes():
    # "I can't open my mouth" answers YES to "difficulty in opening the mouth": never turned into "No"
    assert extraction.extract("b1_mouth_opening", "I can't open my mouth properly").value != "N"


def test_bursts_share_the_same_refusals():
    assert burst._polarity(burst.normalize("nothing like that")) == "N"
    assert burst._polarity(burst.normalize("नसतो")) == "N"


def test_a_natural_refusal_is_accepted_and_the_interview_moves_on(client):  # noqa: F811
    token = login(client)
    rid = client.post("/api/sessions", json={"lang": "en"}, headers={"Authorization": f"Bearer {token}"}).json()["record_id"]
    with client.websocket_connect(f"/ws/session/{rid}?token={token}&lang=en&conv=en&mode=auto") as ws:
        read_until(ws, {"question"}, [])
        ws.send_text(json.dumps({"type": "goto", "field_id": FIELD}))
        read_until(ws, {"question"}, [])
        seen = say(ws, "I don't have a cough")
    kinds = [e["type"] for e in seen]
    assert "reask" not in kinds and "answer_extracted" in kinds
    answer = next(e for e in seen if e["type"] == "answer_extracted")
    assert answer["field_id"] == FIELD and answer["value"] == "N"
