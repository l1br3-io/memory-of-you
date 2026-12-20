"""Tests for memory_of_you.ask.engine: a question answered from the graph with the messages it rests on, or a refusal."""

import asyncio
import os
from datetime import UTC, datetime

import pytest

from memory_of_you.ask import Answer, AskSettings, Citation, RefusalReason, answer
from memory_of_you.ask.engine import read_evidence
from memory_of_you.ask.prompt import SYSTEM_TEXT, AnswerDraft, CitationRef, user_message
from memory_of_you.graph import EpisodeRecord
from memory_of_you.ingest import IngestSettings, plan_chat
from memory_of_you.telegram_export import Chat, ChatKind, Message, MessageKind
from tests.memory_of_you.fakes.graph import FakeGraph

QUESTION = "When did Anna move to Lisbon?"
FIRST = 1709628000  # 2024-03-05T06:40:00Z
WORK = Chat(123, "Work group", ChatKind.PRIVATE_SUPERGROUP)
NOTES = Chat(-100, "Notes", ChatKind.PUBLIC_CHANNEL)


@pytest.fixture(autouse=True)
def no_moy_variables(monkeypatch):
    """No MOY_* variable leaks in from the shell."""
    for name in list(os.environ):
        if name.startswith("MOY_"):
            monkeypatch.delenv(name)


def settings_in(data_dir, **overrides) -> AskSettings:
    """The ask settings for a data directory, with `overrides` on top."""
    return AskSettings(data_dir=data_dir, **overrides)


def ask(question: str, graph: FakeGraph, settings: AskSettings) -> Answer:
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


def at(number: int) -> datetime:
    """The time of message `number`: a minute per number after the first."""
    return datetime.fromtimestamp(FIRST + number * 60, UTC)


def message(
    number: int,
    text: str,
    chat_id: int = 123,
    sender: str = "Anna",
    is_mine: bool = False,
    untimed: bool = False,
) -> Message:
    """Message `number` in a chat, from `sender` or, when it is the owner's own, from no one else."""
    return Message(
        chat_id=chat_id,
        id=number,
        at=None if untimed else at(number),
        kind=MessageKind.MESSAGE,
        sender_id="user7",
        sender=sender,
        is_mine=is_mine,
        text=text,
        reply_to=None,
        edited_at=None,
        forwarded_from=None,
        media_type=None,
    )


def episode_in(chat: Chat, *messages: Message) -> EpisodeRecord:
    """One episode holding exactly these messages of `chat`, its body built by ingest's own planner."""
    (plan,) = plan_chat(chat, list(messages), IngestSettings())
    return EpisodeRecord(plan.uuid, plan.name, plan.body, plan.reference_time)


def episodes_of(*texts: str) -> list[EpisodeRecord]:
    """One episode per text, each holding one message of the work group; every body is built by ingest's own planner."""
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


def retrieved(graph: FakeGraph, *records: EpisodeRecord) -> FakeGraph:
    """The graph as a search leaves it: these episodes retrieved, best first."""
    graph.found = tuple(record.uuid for record in records)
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


# ---- The answered path ----


def draft(answer: str, *named: tuple[int, int], supported: bool = True) -> AnswerDraft:
    """A reply the model could give: whether it is supported, its text, and the messages it names by chat id and message id."""
    return AnswerDraft(
        supported=supported,
        answer=answer,
        citations=[
            CitationRef(chat_id=chat_id, message_id=message_id)
            for chat_id, message_id in named
        ],
    )


def test_a_supported_draft_with_valid_citations_is_answered(tmp_path):
    work = episode_in(
        WORK,
        message(1, "Can you send me the report?"),
        message(2, "Sending it now", is_mine=True),
    )
    graph = retrieved(graph_holding(work), work)
    graph.replies = [draft("Anna asked for the report.", (123, 1), (123, 2))]

    result = ask(QUESTION, graph, settings_in(tmp_path))

    assert result == Answer(
        False,
        "Anna asked for the report.",
        (
            Citation(
                123, "Work group", 1, at(1), "Anna", "Can you send me the report?"
            ),
            Citation(123, "Work group", 2, at(2), "me", "Sending it now"),
        ),
        None,
    )


def test_the_excerpt_is_cut_at_200_characters(tmp_path):
    work = episode_in(WORK, message(1, "x" * 200), message(2, "y" * 250))
    graph = retrieved(graph_holding(work), work)
    graph.replies = [draft("Both.", (123, 1), (123, 2))]

    result = ask(QUESTION, graph, settings_in(tmp_path))

    assert [citation.excerpt for citation in result.citations] == [
        "x" * 200,
        "y" * 200,
    ]


def test_a_citation_named_twice_is_cited_once(tmp_path):
    first, second = episodes_of("one", "two")
    graph = retrieved(graph_holding(first, second), first, second)
    graph.replies = [draft("One and two.", (123, 1), (123, 2), (123, 1))]

    result = ask(QUESTION, graph, settings_in(tmp_path))

    assert [citation.message_id for citation in result.citations] == [1, 2]


def test_citations_are_capped_at_max_citations(tmp_path):
    work = episode_in(
        WORK, *(message(number, f"note {number}") for number in range(1, 13))
    )
    graph = retrieved(graph_holding(work), work)
    graph.replies = [draft("Twelve.", *((123, number) for number in range(1, 13)))]

    result = ask(QUESTION, graph, settings_in(tmp_path))

    assert [citation.message_id for citation in result.citations] == list(range(1, 11))


def test_the_cap_is_the_setting(tmp_path):
    work = episode_in(
        WORK, *(message(number, f"note {number}") for number in range(1, 6))
    )
    graph = retrieved(graph_holding(work), work)
    graph.replies = [draft("Five.", *((123, number) for number in range(1, 6)))]

    result = ask(QUESTION, graph, settings_in(tmp_path, max_citations=3))

    assert [citation.message_id for citation in result.citations] == [1, 2, 3]


def test_the_model_is_shown_the_system_text_then_the_evidence_and_the_question(
    tmp_path,
):
    work = episode_in(WORK, message(1, "Can you send me the report?"))
    notes = episode_in(NOTES, message(5, "a note", chat_id=-100))
    graph = retrieved(graph_holding(notes, work), work, notes)
    graph.replies = [draft("Answered.", (123, 1))]

    ask(QUESTION, graph, settings_in(tmp_path))

    (call,) = graph.completions
    assert call.messages == (
        ("system", SYSTEM_TEXT),
        ("user", user_message([work.content, notes.content], QUESTION)),
    )
    assert (call.response_model, call.model, call.max_tokens) == (
        AnswerDraft,
        None,
        1024,
    )


def test_the_answer_model_and_its_token_limit_reach_the_graph(tmp_path):
    (work,) = episodes_of("one")
    graph = retrieved(graph_holding(work), work)
    graph.replies = [draft("One.", (123, 1))]

    ask(
        QUESTION,
        graph,
        settings_in(tmp_path, answer_model="custom:2b", answer_max_tokens=77),
    )

    (call,) = graph.completions
    assert (call.model, call.max_tokens) == ("custom:2b", 77)


def test_each_citation_carries_the_chat_of_its_own_episode(tmp_path):
    work = episode_in(WORK, message(1, "Can you send me the report?"))
    notes = episode_in(NOTES, message(9, "a note", chat_id=-100))
    graph = retrieved(graph_holding(work, notes), work, notes)
    graph.replies = [draft("Both.", (-100, 9), (123, 1))]

    result = ask(QUESTION, graph, settings_in(tmp_path))

    assert [
        (citation.chat_id, citation.chat_name, citation.message_id)
        for citation in result.citations
    ] == [(-100, "Notes", 9), (123, "Work group", 1)]


def test_a_message_without_a_time_is_cited_with_no_time(tmp_path):
    work = episode_in(WORK, message(1, "an old note", untimed=True))
    graph = retrieved(graph_holding(work), work)
    graph.replies = [draft("An old note.", (123, 1))]

    result = ask(QUESTION, graph, settings_in(tmp_path))

    assert result.citations == (
        Citation(123, "Work group", 1, None, "Anna", "an old note"),
    )


def test_an_unnamed_chat_is_cited_with_no_name(tmp_path):
    group = Chat(77, None, ChatKind.PRIVATE_GROUP)
    episode = episode_in(group, message(1, "hello", chat_id=77))
    graph = retrieved(graph_holding(episode), episode)
    graph.replies = [draft("A hello.", (77, 1))]

    result = ask(QUESTION, graph, settings_in(tmp_path))

    assert result.citations == (Citation(77, None, 1, at(1), "Anna", "hello"),)
