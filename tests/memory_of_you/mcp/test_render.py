"""Tests for memory_of_you.mcp.render: the one string the model reads, of an answer and of a refusal."""

from datetime import UTC, datetime, timedelta, timezone

import pytest

from memory_of_you.ask.engine import REFUSAL_TEXT
from memory_of_you.mcp import wire
from memory_of_you.mcp.engine_client import Answered, Refused
from memory_of_you.mcp.render import answer_text, refusal_text

AT = datetime(2025, 3, 2, 14, 5, tzinfo=UTC)


def citation(
    chat_name: str | None = "Work",
    sent_at: datetime | None = AT,
    sender: str = "Alice",
    excerpt: str = "First day",
    chat_id: int = 987654,
    message_id: int = 123456,
    source: str = "telegram",
    source_label: str = "Telegram",
) -> wire.Citation:
    return wire.Citation(
        chat_id=chat_id,
        chat_name=chat_name,
        message_id=message_id,
        sent_at=sent_at,
        sender=sender,
        excerpt=excerpt,
        source=source,
        source_label=source_label,
    )


def test_an_answer_with_citations_is_the_answer_its_sources_and_one_line_each():
    result = Answered(
        "You moved in March 2025.",
        (
            citation(excerpt="First line\nsecond line"),
            citation(
                chat_name=None,
                sent_at=None,
                sender="me",
                excerpt="A message without a time",
            ),
        ),
    )

    assert answer_text(result) == (
        "You moved in March 2025.\n"
        "\n"
        "Sources:\n"
        "1. Work: Alice, 2025-03-02 14:05: First line\nsecond line\n"
        "2. me: A message without a time"
    )


def test_an_answer_without_citations_has_no_sources_block():
    assert answer_text(Answered("You moved in March 2025.", ())) == (
        "You moved in March 2025."
    )


@pytest.mark.parametrize(
    ("shown", "line"),
    [
        pytest.param(
            citation(),
            "1. Work: Alice, 2025-03-02 14:05: First day",
            id="chat-and-time",
        ),
        pytest.param(
            citation(chat_name=None),
            "1. Alice, 2025-03-02 14:05: First day",
            id="time-only",
        ),
        pytest.param(
            citation(sent_at=None), "1. Work: Alice: First day", id="chat-only"
        ),
        pytest.param(
            citation(chat_name=None, sent_at=None), "1. Alice: First day", id="neither"
        ),
        pytest.param(
            citation(chat_name=""),
            "1. Alice, 2025-03-02 14:05: First day",
            id="an-empty-chat-name-is-none",
        ),
    ],
)
def test_a_citations_line_has_only_what_the_server_sent(shown, line):
    assert (
        answer_text(Answered("An answer.", (shown,)))
        == f"An answer.\n\nSources:\n{line}"
    )


def test_the_owners_own_sender_is_printed_as_it_is_and_the_excerpt_as_sent():
    shown = citation(sender="me", excerpt="  kept as sent \n second line ")

    assert (
        "1. Work: me, 2025-03-02 14:05:   kept as sent \n second line "
        in answer_text(Answered("An answer.", (shown,)))
    )


@pytest.mark.parametrize(
    ("sent_at", "shown_as"),
    [
        pytest.param(
            datetime(2025, 3, 2, 16, 5, tzinfo=timezone(timedelta(hours=2))),
            "2025-03-02 14:05",
            id="another-zone-is-utc",
        ),
        pytest.param(
            datetime(2025, 3, 2, 14, 5),
            "2025-03-02 14:05",
            id="a-time-without-a-zone-is-utc",
        ),
        pytest.param(
            datetime(2025, 3, 2, 14, 5, 59, tzinfo=UTC),
            "2025-03-02 14:05",
            id="no-seconds",
        ),
        pytest.param(
            datetime(2025, 1, 7, 9, 3, tzinfo=UTC), "2025-01-07 09:03", id="padded"
        ),
        pytest.param(
            datetime(999, 12, 31, 23, 59, tzinfo=UTC),
            "0999-12-31 23:59",
            id="a-year-of-four-digits",
        ),
        pytest.param(
            datetime(2025, 3, 2, 2, 30, tzinfo=timezone(timedelta(hours=-7))),
            "2025-03-02 09:30",
            id="across-the-date-line",
        ),
    ],
)
def test_a_time_is_shown_in_utc_to_the_minute(sent_at, shown_as):
    text = answer_text(Answered("An answer.", (citation(sent_at=sent_at),)))

    assert text == f"An answer.\n\nSources:\n1. Work: Alice, {shown_as}: First day"


def test_citations_are_numbered_from_one_in_their_order():
    shown = tuple(citation(excerpt=f"Message {number}") for number in range(1, 13))

    lines = answer_text(Answered("An answer.", shown)).splitlines()

    assert [line.split(": ", 1)[0] for line in lines[3:]] == [
        f"{number}. Work" for number in range(1, 13)
    ]
    assert lines[-1] == "12. Work: Alice, 2025-03-02 14:05: Message 12"


@pytest.mark.parametrize(
    ("reason", "sentence"),
    list(REFUSAL_TEXT.items()),
    ids=lambda value: getattr(value, "value", value),
)
def test_each_refusal_sentence_is_returned_alone_as_the_engine_wrote_it(
    reason, sentence
):
    assert refusal_text(Refused(reason.value, sentence)) == sentence


def test_no_id_is_sent():
    text = answer_text(
        Answered(
            "An answer.", (citation(), citation(chat_id=42, message_id=7, sent_at=None))
        )
    )

    assert "987654" not in text
    assert "123456" not in text
    assert "42" not in text.replace("14:05", "")
    assert "7." not in text
    assert "chatId" not in text and "messageId" not in text
