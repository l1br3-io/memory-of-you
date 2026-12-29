"""Tests for the ask over lines of more than one source: the two asks, the citable key by three things, and the citation's source (SPEC-sources.md, Behaviour 12 to 14)."""

import asyncio
import os
from datetime import UTC, datetime

import pytest

from memory_of_you.ask import Answer, AskSettings, answer
from memory_of_you.ask.prompt import SYSTEM_TEXT, AnswerDraft, CitationRef, user_message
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


def ask(question: str, graph: FakeGraph, settings: AskSettings) -> Answer:
    """`answer` awaited to its end."""
    return asyncio.run(answer(question, graph, settings))


def at(number: int) -> datetime:
    """The time of message `number`: a minute per number after the first."""
    return datetime.fromtimestamp(FIRST + number * 60, UTC)


def message(number: int, text: str, chat_id: int = 123) -> Message:
    """Message `number` in a chat, from Anna."""
    return Message(
        chat_id=chat_id,
        id=number,
        at=at(number),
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


def draft(*named: tuple[int, int]) -> AnswerDraft:
    """A supported reply the model could give, citing the messages `named` by chat id and message id."""
    return AnswerDraft(
        supported=True,
        answer="Anna did.",
        citations=[
            CitationRef(chat_id=chat_id, message_id=message_id)
            for chat_id, message_id in named
        ],
    )


def telegram_episode() -> EpisodeRecord:
    """One episode of the work group, its body built by ingest's own planner in today's form."""
    (plan,) = plan_chat(
        WORK, [message(1, "Can you send me the report?")], IngestSettings()
    )
    return EpisodeRecord(plan.uuid, plan.name, plan.body, plan.reference_time)


def retrieved(*records: EpisodeRecord) -> FakeGraph:
    """A fake graph that knows exactly these episodes and finds them, best first."""
    graph = FakeGraph()
    graph.episodes = {record.uuid: record for record in records}
    graph.found = tuple(record.uuid for record in records)
    return graph


# ---- Premise 3: the Telegram ask sends what it sent (written against the names of today, and not edited after) ----


def test_premise_the_telegram_ask_sends_todays_system_text_user_message_and_model(
    tmp_path,
):
    record = telegram_episode()
    graph = retrieved(record)
    graph.replies = [draft((123, 1))]

    ask(QUESTION, graph, settings_in(tmp_path))

    (completion,) = graph.completions
    assert completion.messages == (
        ("system", SYSTEM_TEXT),
        ("user", user_message((record.content,), QUESTION)),
    )
    assert completion.response_model is AnswerDraft


def test_premise_a_retry_sends_the_system_text_with_the_added_line_under_it(tmp_path):
    record = telegram_episode()
    graph = retrieved(record)
    # The first reply cites nothing, so the second ask carries that line.
    graph.replies = [draft(), draft((123, 1))]

    ask(QUESTION, graph, settings_in(tmp_path))

    first, second = graph.completions
    assert first.messages[0] == ("system", SYSTEM_TEXT)
    assert second.messages == (
        (
            "system",
            f"{SYSTEM_TEXT}\nYour last reply cited no line of the messages. Cite the chat id and message id of each line you used, or set supported to false.",
        ),
        ("user", user_message((record.content,), QUESTION)),
    )
    assert second.response_model is AnswerDraft
