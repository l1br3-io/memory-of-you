"""The transcript's check of decision 8: what `clean` keeps, drops and cuts, and the question's limit pinned to the request's.

The transcript comes from a model, so it is untrusted text: trimmed, each
run of whitespace one space, control characters gone, and cut to the length
a question can take. Nothing is refused for what it says; the owner reads it
in the field before anything is asked.
"""

import pytest
from pydantic import ValidationError

from memory_of_you.api.schemas import AnswerRequest
from memory_of_you.speech.text import QUESTION_MAX_CHARS, clean


def test_the_transcript_is_cut_to_the_questions_limit_of_500_characters():
    assert QUESTION_MAX_CHARS == 500


def test_the_request_takes_500_characters():
    request = AnswerRequest(question="a" * QUESTION_MAX_CHARS)

    assert len(request.question) == QUESTION_MAX_CHARS


def test_the_request_refuses_501_characters():
    with pytest.raises(ValidationError):
        AnswerRequest(question="a" * (QUESTION_MAX_CHARS + 1))


@pytest.mark.parametrize(
    "text", ["", "   ", "\n \t \n"], ids=["empty", "spaces", "whitespace only"]
)
def test_nothing_or_only_whitespace_cleans_to_the_empty_string(text):
    assert clean(text) == ""


def test_a_transcript_is_trimmed():
    assert clean("  When did Anna move to Lisbon?  ") == "When did Anna move to Lisbon?"


def test_each_run_of_whitespace_becomes_one_space():
    assert clean("one\nand\ttwo   three") == "one and two three"


@pytest.mark.parametrize(
    "control", ["\x00", "\x07", "\x1b", "\x7f"], ids=["nul", "bell", "escape", "delete"]
)
def test_a_control_character_is_dropped(control):
    assert clean(f"one{control} two") == "one two"


def test_control_characters_only_clean_to_the_empty_string():
    assert clean("\x00\x07\x1b\x7f") == ""


def test_a_transcript_of_10000_characters_is_cut_to_500():
    assert clean("a" * 10_000) == "a" * QUESTION_MAX_CHARS
