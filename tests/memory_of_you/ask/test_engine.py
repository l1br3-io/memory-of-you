"""Tests for memory_of_you.ask.engine: a question answered from the graph with the messages it rests on, or a refusal."""

import asyncio

import pytest

from memory_of_you.ask import AskSettings, RefusalReason, answer
from tests.memory_of_you.fakes.graph import FakeGraph

QUESTION = "When did Anna move to Lisbon?"


def settings_in(data_dir, **overrides) -> AskSettings:
    """The ask settings for a data directory, with `overrides` on top."""
    return AskSettings(data_dir=data_dir, **overrides)


def ask(question: str, graph: FakeGraph, settings: AskSettings):
    """`answer` awaited to its end."""
    return asyncio.run(answer(question, graph, settings))


# ---- Nothing retrieved ----


def test_no_episode_found_is_a_refusal_written_by_this_module(tmp_path):
    graph = FakeGraph()

    result = ask(QUESTION, graph, settings_in(tmp_path))

    assert result.is_refused is True
    assert result.text == "Nothing in your history matches this question."
    assert result.citations == ()
    assert result.reason is RefusalReason.NOTHING_RETRIEVED


def test_nothing_retrieved_reads_no_episode_and_asks_no_model(tmp_path):
    graph = FakeGraph()

    ask(QUESTION, graph, settings_in(tmp_path))

    assert graph.searches == [QUESTION]
    assert graph.reads == []
    assert graph.completions == []


@pytest.mark.parametrize(
    "blank", ["", "   ", "\n\t "], ids=["empty", "spaces", "whitespace"]
)
def test_a_blank_question_is_refused_before_the_graph_is_touched(tmp_path, blank):
    graph = FakeGraph()

    with pytest.raises(ValueError, match="1 to 500"):
        ask(blank, graph, settings_in(tmp_path))

    assert (graph.searches, graph.reads, graph.completions) == ([], [], [])


def test_a_question_over_the_limit_after_trimming_is_refused_before_the_graph_is_touched(
    tmp_path,
):
    graph = FakeGraph()

    with pytest.raises(ValueError, match="1 to 500"):
        ask("x" * 501, graph, settings_in(tmp_path))

    assert (graph.searches, graph.reads, graph.completions) == ([], [], [])


def test_the_limit_is_the_setting(tmp_path):
    graph = FakeGraph()

    with pytest.raises(ValueError, match="1 to 20"):
        ask("x" * 21, graph, settings_in(tmp_path, question_max_chars=20))

    assert graph.searches == []


def test_a_question_at_the_limit_is_searched_trimmed(tmp_path):
    graph = FakeGraph()

    ask(f"  {'x' * 500}  ", graph, settings_in(tmp_path))

    assert graph.searches == ["x" * 500]
