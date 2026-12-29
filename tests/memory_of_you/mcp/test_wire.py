"""Tests for memory_of_you.mcp.wire: the contract between the API's models and the three of this module."""

import ast
import inspect
import json
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from memory_of_you.api import schemas as api
from memory_of_you.ask import AskSettings, RefusalReason
from memory_of_you.mcp import wire

AT = datetime(2025, 3, 2, 14, 5, tzinfo=UTC)


def api_answered() -> api.Answered:
    """An answer as the API serializes one: by the local model, with two citations, one without a chat name and without a time."""
    return api.Answered(
        model=api.ModelInfo(kind="local", name="deepseek-r1:7b"),
        answer=api.AnswerBody(
            text="You moved in March 2025.",
            citations=[
                api.Citation(
                    chat_id=1,
                    chat_name="Work",
                    message_id=10,
                    sent_at=AT,
                    sender="Alice",
                    excerpt="First line\nsecond line",
                    source="telegram",
                    source_label="Telegram",
                ),
                api.Citation(
                    chat_id=2,
                    chat_name=None,
                    message_id=11,
                    sent_at=None,
                    sender="me",
                    excerpt="A message without a time",
                    source="telegram",
                    source_label="Telegram",
                ),
            ],
        ),
    )


def api_refused(reason: RefusalReason) -> api.Refused:
    return api.Refused(
        refusal=api.RefusalBody(
            reason=reason, text="Your history does not contain an answer to this."
        )
    )


def api_envelope() -> api.ErrorEnvelope:
    return api.ErrorEnvelope(
        error=api.ErrorBody(
            code="OLLAMA_UNREACHABLE",
            message="Ollama cannot answer now. Missing models: a, b.",
        )
    )


def citations(shown) -> list[tuple]:
    return [
        (
            c.chat_id,
            c.chat_name,
            c.message_id,
            c.sent_at,
            c.sender,
            c.excerpt,
            c.source,
            c.source_label,
        )
        for c in shown
    ]


def test_an_answer_crosses_both_ways():
    sent = api_answered()

    read = wire.Answered.model_validate_json(sent.model_dump_json())
    back = api.Answered.model_validate_json(read.model_dump_json())

    assert read.status == "ANSWERED"
    assert read.answer.text == sent.answer.text
    assert citations(read.answer.citations) == citations(sent.answer.citations)
    assert back == sent


@pytest.mark.parametrize("field", ["source", "sourceLabel"])
@pytest.mark.parametrize(
    "as_sent", ["left out", "null", "a number"], ids=["left-out", "null", "a-number"]
)
def test_a_citation_without_its_source_or_its_label_is_refused_by_the_reader(
    field, as_sent
):
    sent = json.loads(api_answered().model_dump_json())
    citation = sent["answer"]["citations"][0]
    if as_sent == "left out":
        del citation[field]
    else:
        citation[field] = None if as_sent == "null" else 7

    with pytest.raises(ValidationError, match=field):
        wire.parse_body(sent)


@pytest.mark.parametrize("reason", list(RefusalReason))
def test_a_refusal_crosses_both_ways_for_each_reason(reason):
    sent = api_refused(reason)

    read = wire.Refused.model_validate_json(sent.model_dump_json())
    back = api.Refused.model_validate_json(read.model_dump_json())

    assert read.status == "REFUSED"
    assert (read.refusal.reason, read.refusal.text) == (
        reason.value,
        sent.refusal.text,
    )
    assert back == sent


def test_an_error_envelope_crosses_both_ways():
    sent = api_envelope()

    read = wire.ErrorEnvelope.model_validate_json(sent.model_dump_json())
    back = api.ErrorEnvelope.model_validate_json(read.model_dump_json())

    assert (read.error.code, read.error.message) == (
        sent.error.code,
        sent.error.message,
    )
    assert back == sent


def test_the_envelope_holds_a_code_and_a_message_within_their_bounds():
    at_the_bound = wire.ErrorEnvelope.model_validate(
        {"error": {"code": "A" * 32, "message": "x" * 200}}
    )
    assert (at_the_bound.error.code, at_the_bound.error.message) == (
        "A" * 32,
        "x" * 200,
    )

    for code in ("lower_case", "A" * 33, "", "HAS SPACE", "OK\n"):
        with pytest.raises(ValidationError, match="code"):
            wire.ErrorEnvelope.model_validate(
                {"error": {"code": code, "message": "Fine."}}
            )
    with pytest.raises(ValidationError, match="message"):
        wire.ErrorEnvelope.model_validate(
            {"error": {"code": "FINE", "message": "x" * 201}}
        )


@pytest.mark.parametrize(
    ("sent", "kind"),
    [
        (api_answered(), wire.Answered),
        (api_refused("NOT_IN_HISTORY"), wire.Refused),
        (api_envelope(), wire.ErrorEnvelope),
    ],
)
def test_parse_body_tells_the_three_shapes_apart(sent, kind):
    read = wire.parse_body(sent.model_dump())

    assert isinstance(read, kind)
    assert read == kind.model_validate(sent.model_dump())


@pytest.mark.parametrize(
    "held",
    [
        None,
        [],
        "text",
        7,
        {},
        {"status": "PENDING"},
        {"status": "ANSWERED"},
        {"error": "flat"},
        {"error": {}},
    ],
)
def test_parse_body_refuses_what_is_none_of_the_three_shapes(held):
    with pytest.raises(ValidationError):
        wire.parse_body(held)


@pytest.mark.parametrize(
    "question",
    [
        "",
        " ",
        "  \n\t",
        "x",
        "x" * 500,
        "x" * 501,
        " " + "x" * 500 + " ",
        " " + "x" * 501 + " ",
        "\n\tx\t",
    ],
)
def test_the_bound_on_a_question_is_the_apis(question):
    try:
        api.AnswerRequest(question=question)
        the_api_accepts = True
    except ValueError:
        the_api_accepts = False

    assert wire.question_in_range(question) is the_api_accepts


def test_the_bound_is_five_hundred_as_the_apis_setting_says():
    assert wire.QUESTION_MAX_CHARS == 500
    assert wire.QUESTION_MAX_CHARS == AskSettings().question_max_chars


def test_wire_imports_no_other_module_of_this_project():
    tree = ast.parse(inspect.getsource(wire))
    imported = [
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    ] + [
        node.module
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.level == 0
    ]
    relative = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.level
    ]

    assert relative == []
    assert [name for name in imported if name.split(".")[0] == "memory_of_you"] == []
