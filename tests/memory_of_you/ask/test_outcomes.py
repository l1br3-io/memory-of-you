"""Tests for how a call into memory_of_you.ask.engine ends when it goes wrong, and for the one record written of every call."""

import logging
import os
import time
from contextlib import nullcontext

import pytest

from memory_of_you.ask import AskError, AskTimeout
from memory_of_you.graph import EpisodeRecord, GraphError
from memory_of_you.telegram_export import Chat, ChatKind
from tests.memory_of_you.ask.test_engine import (
    QUESTION,
    WORK,
    ask,
    draft,
    episode_in,
    episodes_of,
    graph_holding,
    message,
    retrieved,
    settings_in,
)
from tests.memory_of_you.fakes.graph import FakeGraph

# Every call into the graph that could hang.
CALLS = ("search", "get_episodes", "complete_json")
# The logger the engine writes its one record of a call to.
ENGINE_LOGGER = "memory_of_you.ask.engine"
# Markers that would show a leak: a chat name, a sender, a line, a reply, an error's text.
CHAT_MARKER = "MarkerChatName"
SENDER_MARKER = "MarkerSender"
LINE_MARKER = "MarkerLineText"
REPLY_MARKER = "MarkerReplyText"
ERROR_MARKER = "MarkerFromError"
MARKERS = (
    QUESTION,
    CHAT_MARKER,
    SENDER_MARKER,
    LINE_MARKER,
    REPLY_MARKER,
    ERROR_MARKER,
)


@pytest.fixture(autouse=True)
def no_moy_variables(monkeypatch):
    """No MOY_* variable leaks in from the shell."""
    for name in list(os.environ):
        if name.startswith("MOY_"):
            monkeypatch.delenv(name)


def ready_graph() -> FakeGraph:
    """A graph that finds one episode of one line and answers it on the first call."""
    (work,) = episodes_of("one")
    graph = retrieved(graph_holding(work), work)
    graph.replies = [draft("One.", (123, 1))]
    return graph


def graph_failure(code: str) -> GraphError:
    """A graph error as the real graph raises one: named by the exception's class, not its text."""
    return GraphError(code, "The call failed (RuntimeError).", "RuntimeError")


def ending(raised: type[Exception] | None):
    """A context that expects `raised`, or nothing when the call ends in an answer."""
    return nullcontext() if raised is None else pytest.raises(raised)


def marker_graph() -> FakeGraph:
    """A graph that finds one episode made of markers."""
    chat = Chat(123, CHAT_MARKER, ChatKind.PRIVATE_SUPERGROUP)
    episode = episode_in(chat, message(1, LINE_MARKER, sender=SENDER_MARKER))
    return retrieved(graph_holding(episode), episode)


def answered(graph: FakeGraph) -> None:
    graph.replies = [draft(f"{REPLY_MARKER}.", (123, 1))]


def unsupported(graph: FakeGraph) -> None:
    graph.replies = [draft(f"{REPLY_MARKER}.", (123, 1), supported=False)]


def invented_twice(graph: FakeGraph) -> None:
    graph.replies = [
        draft(f"{REPLY_MARKER}.", (999, 1)),
        draft(f"{REPLY_MARKER}.", (999, 2)),
    ]


def found_nothing(graph: FakeGraph) -> None:
    graph.found = ()


def hanging(graph: FakeGraph) -> None:
    graph.hangs.add("complete_json")


def failing(graph: FakeGraph) -> None:
    graph.raises["search"] = graph_failure("GRAPH_SEARCH_FAILED")


def broken(graph: FakeGraph) -> None:
    graph.raises["search"] = RuntimeError(f"{ERROR_MARKER}: {QUESTION}")


# How a call can end: its outcome, what makes it so, and what leaves `answer`.
OUTCOMES = [
    ("answered", answered, None),
    ("not-in-history", unsupported, None),
    ("invalid-model-output", invented_twice, None),
    ("nothing-retrieved", found_nothing, None),
    ("timed-out", hanging, AskTimeout),
    ("graph-error", failing, GraphError),
    ("ask-error", broken, AskError),
]


def engine_records(caplog) -> list[logging.LogRecord]:
    """The records the engine wrote; asyncio's own debug record is left out."""
    return [record for record in caplog.records if record.name == ENGINE_LOGGER]


# ---- Out of time ----


@pytest.mark.parametrize("call", CALLS)
def test_a_call_into_the_graph_that_never_returns_runs_out_of_time(tmp_path, call):
    graph = ready_graph()
    graph.hangs.add(call)

    with pytest.raises(AskTimeout) as raised:
        ask(QUESTION, graph, settings_in(tmp_path, answer_timeout_seconds=0.05))

    # Nothing partial comes back, and the error names nothing of the question.
    assert QUESTION not in str(raised.value)


def test_the_time_a_call_has_is_the_setting(tmp_path):
    graph = ready_graph()
    graph.hangs.add("complete_json")

    started = time.perf_counter()
    with pytest.raises(AskTimeout):
        ask(QUESTION, graph, settings_in(tmp_path, answer_timeout_seconds=0.2))

    assert time.perf_counter() - started >= 0.2


# ---- Failures ----


@pytest.mark.parametrize(
    ("call", "code"),
    [
        ("search", "GRAPH_SEARCH_FAILED"),
        # A code the real graph does not raise today: its read is not wrapped.
        ("get_episodes", "GRAPH_READ_FAILED"),
    ],
)
def test_a_graph_error_from_the_search_or_the_read_passes_through_unchanged(
    tmp_path, call, code
):
    graph = ready_graph()
    failure = graph_failure(code)
    graph.raises[call] = failure

    with pytest.raises(GraphError) as raised:
        ask(QUESTION, graph, settings_in(tmp_path))

    assert raised.value is failure


def test_a_graph_error_from_the_model_call_passes_through_unchanged_too(tmp_path):
    # SPEC-ask.md step 7 names the search and the read; its testing list, and
    # SPEC-api.md, say any GraphError does.
    graph = ready_graph()
    failure = graph_failure("GRAPH_LLM_FAILED")
    graph.replies = [failure]

    with pytest.raises(GraphError) as raised:
        ask(QUESTION, graph, settings_in(tmp_path))

    assert raised.value is failure
    assert len(graph.completions) == 1


@pytest.mark.parametrize("call", CALLS)
def test_any_other_exception_becomes_an_ask_error_with_code_answer_failed(
    tmp_path, call
):
    graph = ready_graph()
    graph.raises[call] = RuntimeError(f"{ERROR_MARKER}: {QUESTION}")

    with pytest.raises(AskError) as raised:
        ask(QUESTION, graph, settings_in(tmp_path))

    error = raised.value
    assert error.code == "ANSWER_FAILED"
    assert error.hint == "RuntimeError"
    # The original exception is replaced, not kept: neither its text nor its traceback travels.
    assert QUESTION not in str(error)
    assert (error.__cause__, error.__context__) == (None, None)


# ---- The record of a call ----


@pytest.mark.parametrize(
    ("_outcome", "arrange", "raised"),
    OUTCOMES,
    ids=[outcome for outcome, _, _ in OUTCOMES],
)
def test_no_log_record_carries_the_question_an_episode_a_line_or_a_reply(
    tmp_path, caplog, _outcome, arrange, raised
):
    graph = marker_graph()
    arrange(graph)
    caplog.set_level(logging.DEBUG)

    with ending(raised):
        ask(QUESTION, graph, settings_in(tmp_path, answer_timeout_seconds=0.05))

    # The markers were there to leak: the question was searched, and the line went to the model.
    assert graph.searches == [QUESTION]
    assert all(LINE_MARKER in call.messages[1][1] for call in graph.completions)
    assert len(engine_records(caplog)) == 1
    for marker in MARKERS:
        assert marker not in caplog.text


def fields_of(caplog) -> dict[str, str]:
    """The one record of a call, as the fields of its line."""
    (record,) = engine_records(caplog)
    event, *fields = record.getMessage().split(" ")
    return {
        "event": event.removeprefix("ask."),
        **dict(field.split("=", 1) for field in fields),
    }


def test_the_record_of_an_answer_carries_its_counts_and_how_long_it_took(
    tmp_path, caplog
):
    caplog.set_level(logging.INFO)

    ask(QUESTION, ready_graph(), settings_in(tmp_path))

    fields = fields_of(caplog)
    assert float(fields.pop("seconds")) >= 0
    assert fields == {
        "event": "answered",
        "question_chars": str(len(QUESTION)),
        "episodes": "1",
        "lines": "1",
        "skipped": "0",
        "asks": "1",
        "citations": "1",
    }


def test_the_record_counts_the_lines_shown_and_the_bodies_left_out(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    work = episode_in(WORK, message(1, "one"), message(2, "two"))
    unparseable = EpisodeRecord(
        "broken", "telegram:123#1:1-2", "not an episode body", work.valid_at
    )
    graph = retrieved(graph_holding(work, unparseable), work, unparseable)
    graph.replies = [draft("One and two.", (123, 2), (123, 1))]

    ask(QUESTION, graph, settings_in(tmp_path))

    fields = fields_of(caplog)
    float(fields.pop("seconds"))
    assert fields == {
        "event": "answered",
        "question_chars": str(len(QUESTION)),
        "episodes": "1",
        "lines": "2",
        "skipped": "1",
        "asks": "1",
        "citations": "2",
    }


@pytest.mark.parametrize(
    ("arrange", "reason", "asks"),
    [
        (unsupported, "NOT_IN_HISTORY", "1"),
        (invented_twice, "INVALID_MODEL_OUTPUT", "2"),
        (found_nothing, "NOTHING_RETRIEVED", "0"),
    ],
    ids=["not-in-history", "invalid-model-output", "nothing-retrieved"],
)
def test_the_record_of_a_refusal_carries_its_reason(
    tmp_path, caplog, arrange, reason, asks
):
    caplog.set_level(logging.INFO)
    graph = ready_graph()
    arrange(graph)

    ask(QUESTION, graph, settings_in(tmp_path))

    fields = fields_of(caplog)
    float(fields.pop("seconds"))
    assert fields["event"] == "refused"
    assert (fields["reason"], fields["asks"], fields["citations"]) == (
        reason,
        asks,
        "0",
    )
    assert "code" not in fields


@pytest.mark.parametrize(
    ("arrange", "raised", "event", "code"),
    [
        (hanging, AskTimeout, "timed_out", None),
        (failing, GraphError, "graph_error", "GRAPH_SEARCH_FAILED"),
        (broken, AskError, "failed", "ANSWER_FAILED"),
    ],
    ids=["timed-out", "graph-error", "ask-error"],
)
def test_the_record_of_a_call_that_failed_names_what_failed(
    tmp_path, caplog, arrange, raised, event, code
):
    caplog.set_level(logging.INFO)
    graph = ready_graph()
    arrange(graph)

    with pytest.raises(raised):
        ask(QUESTION, graph, settings_in(tmp_path, answer_timeout_seconds=0.05))

    fields = fields_of(caplog)
    float(fields.pop("seconds"))
    assert fields.pop("code", None) == code
    assert fields["event"] == event
    assert fields["question_chars"] == str(len(QUESTION))
