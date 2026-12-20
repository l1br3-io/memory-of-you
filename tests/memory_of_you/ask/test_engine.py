"""Tests for memory_of_you.ask.engine: a question answered from the graph with the messages it rests on, or a refusal."""

import asyncio
import os
from datetime import UTC, datetime

import pytest

from memory_of_you.ask import AskSettings, RefusalReason, answer
from memory_of_you.ask.engine import read_evidence
from memory_of_you.graph import EpisodeRecord
from memory_of_you.ingest import IngestSettings, plan_chat
from memory_of_you.telegram_export import Chat, ChatKind, Message, MessageKind
from tests.memory_of_you.fakes.graph import FakeGraph

QUESTION = "When did Anna move to Lisbon?"
FIRST = 1709628000  # 2024-03-05T06:40:00Z
WORK = Chat(123, "Work group", ChatKind.PRIVATE_SUPERGROUP)


@pytest.fixture(autouse=True)
def no_moy_variables(monkeypatch):
    """No MOY_* variable leaks in from the shell."""
    for name in list(os.environ):
        if name.startswith("MOY_"):
            monkeypatch.delenv(name)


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


# ---- Evidence ----


def message(number: int, text: str) -> Message:
    """Message `number` from Anna in the work group, a minute per number after the first."""
    return Message(
        chat_id=123,
        id=number,
        at=datetime.fromtimestamp(FIRST + number * 60, UTC),
        kind=MessageKind.MESSAGE,
        sender_id="user7",
        sender="Anna",
        is_mine=False,
        text=text,
        reply_to=None,
        edited_at=None,
        forwarded_from=None,
        media_type=None,
    )


def episodes_of(*texts: str) -> list[EpisodeRecord]:
    """One episode per text, each holding one message; every body is built by ingest's own planner."""
    messages = [message(number, text) for number, text in enumerate(texts, start=1)]
    plans = plan_chat(WORK, messages, IngestSettings(episode_max_messages=1))
    return [
        EpisodeRecord(plan.uuid, plan.name, plan.body, plan.reference_time)
        for plan in plans
    ]


def graph_holding(*records: EpisodeRecord) -> FakeGraph:
    """A fake graph that knows exactly these episodes."""
    graph = FakeGraph()
    graph.episodes = {record.uuid: record for record in records}
    return graph


def room(*records: EpisodeRecord) -> int:
    """The characters these bodies take in the user message, the breaks between them included."""
    return sum(len(record.content) for record in records) + 2 * (len(records) - 1)


def read(graph: FakeGraph, uuids: tuple[str, ...], max_chars: int):
    """`read_evidence` awaited to its end."""
    return asyncio.run(read_evidence(graph, uuids, max_chars))


def test_every_episode_goes_in_while_the_budget_holds_it():
    first, second, third = episodes_of("one", "two", "three")
    graph = graph_holding(first, second, third)

    evidence = read(
        graph, (first.uuid, second.uuid, third.uuid), room(first, second, third)
    )

    assert evidence.bodies == (first.content, second.content, third.content)
    assert evidence.skipped == 0


def test_an_episode_that_does_not_fit_ends_the_evidence_even_though_a_later_one_would():
    big, bigger, small = episodes_of("x" * 300, "y" * 400, "z")
    graph = graph_holding(big, bigger, small)

    # The small one would fit after the big one, if the reader went on past the bigger one.
    evidence = read(
        graph,
        (big.uuid, bigger.uuid, small.uuid),
        room(big, small),
    )

    assert evidence.bodies == (big.content,)


def test_episodes_keep_the_rank_order_they_were_retrieved_in():
    first, second, third = episodes_of("one", "two", "three")
    graph = graph_holding(first, second, third)

    evidence = read(
        graph, (third.uuid, first.uuid, second.uuid), room(first, second, third)
    )

    assert evidence.bodies == (third.content, first.content, second.content)


def test_the_first_episode_goes_in_even_when_it_alone_exceeds_the_budget():
    (only,) = episodes_of("x" * 300)
    graph = graph_holding(only)

    evidence = read(graph, (only.uuid,), 10)

    assert evidence.bodies == (only.content,)


def test_the_break_between_two_episodes_is_counted_in_the_budget():
    first, second = episodes_of("one", "two")
    graph = graph_holding(first, second)
    uuids = (first.uuid, second.uuid)

    assert read(graph, uuids, room(first, second)).bodies == (
        first.content,
        second.content,
    )
    assert read(graph, uuids, room(first, second) - 1).bodies == (first.content,)


def test_a_body_that_does_not_parse_is_skipped_and_counted():
    first, second = episodes_of("one", "two")
    broken = EpisodeRecord(
        "broken",
        "telegram:123#1:2-2",
        "not an episode body",
        datetime.fromtimestamp(FIRST, UTC),
    )
    graph = graph_holding(first, broken, second)

    # The budget holds the two good bodies and nothing more: the broken one took no room.
    evidence = read(graph, (first.uuid, broken.uuid, second.uuid), room(first, second))

    assert evidence.bodies == (first.content, second.content)
    assert evidence.skipped == 1


def test_only_the_retrieved_episodes_become_evidence():
    first, second, third = episodes_of("one", "two", "three")
    graph = graph_holding(first, second, third)

    evidence = read(graph, (second.uuid, first.uuid), 6000)

    assert evidence.bodies == (second.content, first.content)
    assert graph.reads == [(second.uuid, first.uuid)]


def test_an_episode_the_graph_does_not_hold_is_left_out():
    first, second = episodes_of("one", "two")
    graph = graph_holding(first, second)

    evidence = read(graph, (first.uuid, "gone", second.uuid), 6000)

    assert evidence.bodies == (first.content, second.content)


def test_each_episode_is_read_back_into_its_lines():
    (only,) = episodes_of("Can you send me the report?")
    graph = graph_holding(only)

    evidence = read(graph, (only.uuid,), 6000)

    (shown,) = evidence.episodes
    assert shown.body == only.content
    (line,) = shown.parsed.lines
    assert (line.chat_id, line.message_id, line.sender, line.text) == (
        123,
        1,
        "Anna",
        "Can you send me the report?",
    )
