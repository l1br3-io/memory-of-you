"""Tests for memory_of_you.ingest.episodes: the episode body, rendered and parsed exactly."""

from datetime import UTC, datetime, timedelta, timezone

import pytest

from memory_of_you.ingest import CitedLine, EpisodeHeader, ParsedEpisode, parse_body
from memory_of_you.ingest.episodes import render_body
from memory_of_you.telegram_export import Message, MessageKind

WORK = EpisodeHeader(chat_id=123, chat_name="Work group", kind="private_supergroup")
AT = datetime(2024, 3, 5, 14, 2, 11, tzinfo=UTC)
STAMP = "2024-03-05T14:02:11Z"
MARKER = "MARKER-the-private-text"
GOOD_HEADER = "# Telegram chat 123: Work group (private_supergroup)"
GOOD_LINE = f"[c=123 m=501 t={STAMP} from=Anna] Can you send me the report?"

# A label as a message carries it, and as the body writes it.
LABELS = [
    ("plain", "Anna", "Anna"),
    ("bracket", "a]b", "a\\]b"),
    ("backslash", "a\\b", "a\\\\b"),
    ("bracket-space", "a] b", "a\\] b"),
    ("an-escaped-bracket", "\\]", "\\\\\\]"),
    ("everything", "a\\] b\\ c", "a\\\\\\] b\\\\ c"),
]

# A text as a message carries it, and as the body writes it.
TEXTS = [
    ("plain", "Can you send me the report?", "Can you send me the report?"),
    ("bracket-space", "see ] here", "see ] here"),
    (
        "a-line-lookalike",
        "[c=1 m=2 t=x from=y] in a text",
        "[c=1 m=2 t=x from=y] in a text",
    ),
    ("backslashes", "C:\\Users\\Anna] and \\\\]", "C:\\Users\\Anna] and \\\\]"),
    ("a-newline", "line one\nline two", "line one line two"),
    ("a-windows-newline", "line one\r\nline two", "line one line two"),
    ("a-trailing-newline", "ends\n", "ends "),
    ("a-leading-newline", "\nstarts", " starts"),
    (
        "placeholders",
        "[photo] [service: phone_call by Anna]",
        "[photo] [service: phone_call by Anna]",
    ),
    ("empty", "", ""),
    ("spaces", "  leading and trailing  ", "  leading and trailing  "),
]

# A chat name as a header carries it, and as `parse_body` hands it back.
NAMES = [
    ("named", "Work group", "Work group"),
    ("brackets", "Work (group) [x] (y)", "Work (group) [x] (y)"),
    ("a-kind-word-in-the-name", "Work (saved_messages)", "Work (saved_messages)"),
    ("a-colon", "Note: hello", "Note: hello"),
    ("a-trailing-space", "Work ", "Work "),
    ("unnamed", None, None),
    ("the-unnamed-word", "(unnamed)", None),
    ("empty", "", ""),
]

MALFORMED = [
    ("empty", ""),
    ("a-line-only", GOOD_LINE),
    ("another-prefix", "# Chat 123: Work group (private_supergroup)"),
    ("no-kind", "# Telegram chat 123: Work group)"),
    ("unclosed-kind", "# Telegram chat 123: Work group (private_supergroup"),
    ("an-empty-kind", "# Telegram chat 123: Work group ()"),
    ("no-id", "# Telegram chat : Work group (private_supergroup)"),
    ("a-word-for-an-id", "# Telegram chat twelve: Work group (private_supergroup)"),
    ("a-header-only", GOOD_HEADER),
    ("a-blank-last-line", f"{GOOD_HEADER}\n{GOOD_LINE}\n"),
    ("a-bare-line", f"{GOOD_HEADER}\njust text"),
    ("no-time", f"{GOOD_HEADER}\n[c=123 m=501 from=Anna] text"),
    (
        "another-time-format",
        f"{GOOD_HEADER}\n[c=123 m=501 t=2024-03-05 14:02:11Z from=Anna] text",
    ),
    (
        "an-impossible-date",
        f"{GOOD_HEADER}\n[c=123 m=501 t=2024-13-05T14:02:11Z from=Anna] text",
    ),
    (
        "an-impossible-hour",
        f"{GOOD_HEADER}\n[c=123 m=501 t=2024-03-05T24:02:11Z from=Anna] text",
    ),
    (
        "a-fractional-second",
        f"{GOOD_HEADER}\n[c=123 m=501 t=2024-03-05T14:02:11.5Z from=Anna] text",
    ),
    ("no-label-end", f"{GOOD_HEADER}\n[c=123 m=501 t={STAMP} from=Anna text"),
    (
        "an-escaped-label-end",
        f"{GOOD_HEADER}\n[c=123 m=501 t={STAMP} from=Anna\\] text",
    ),
    ("an-unknown-escape", f"{GOOD_HEADER}\n[c=123 m=501 t={STAMP} from=An\\na] text"),
    ("no-from", f"{GOOD_HEADER}\n[c=123 m=501 t={STAMP} Anna] text"),
    (
        "no-space-after-the-label",
        f"{GOOD_HEADER}\n[c=123 m=501 t={STAMP} from=Anna]text",
    ),
    ("a-decimal-id", f"{GOOD_HEADER}\n[c=123.0 m=501 t={STAMP} from=Anna] text"),
]


def message(
    message_id: int,
    at: datetime = AT,
    *,
    chat_id: int = 123,
    sender: str | None = None,
    from_id: str | None = None,
    is_mine: bool | None = None,
    text: str = "",
) -> Message:
    """One message with the fields the body reads; everything else is empty."""
    return Message(
        chat_id=chat_id,
        id=message_id,
        at=at,
        kind=MessageKind.MESSAGE,
        sender_id=from_id,
        sender=sender,
        is_mine=is_mine,
        text=text,
        reply_to=None,
        edited_at=None,
        forwarded_from=None,
        media_type=None,
    )


def cited(message_id: int, sender: str, text: str, at: datetime = AT) -> CitedLine:
    """What one message of the work group comes back as."""
    return CitedLine(
        chat_id=123, message_id=message_id, at=at, sender=sender, text=text
    )


def line_of(body: str) -> str:
    """The one message line of a one-message body."""
    return body.split("\n")[1]


def test_a_body_is_one_header_line_and_one_line_per_message():
    messages = [
        message(
            501,
            sender="Anna",
            from_id="user7",
            is_mine=False,
            text="Can you send me the report?",
        ),
        message(
            502,
            at=AT + timedelta(minutes=1, seconds=29),
            sender="The owner",
            from_id="user5",
            is_mine=True,
            text="Sending it now",
        ),
    ]

    body = render_body(WORK, messages)

    assert body == (
        "# Telegram chat 123: Work group (private_supergroup)\n"
        "[c=123 m=501 t=2024-03-05T14:02:11Z from=Anna] Can you send me the report?\n"
        "[c=123 m=502 t=2024-03-05T14:03:40Z from=me] Sending it now"
    )


@pytest.mark.parametrize(
    ("fields", "label"),
    [
        ({"is_mine": True, "sender": "The owner", "from_id": "user5"}, "me"),
        ({"is_mine": False, "sender": "Anna", "from_id": "user7"}, "Anna"),
        ({"is_mine": None, "sender": "Anna", "from_id": "user7"}, "Anna"),
        ({"is_mine": False, "sender": None, "from_id": "user7"}, "user7"),
        ({"is_mine": None, "sender": None, "from_id": None}, ""),
    ],
    ids=["own", "named", "an-unnamed-owner", "id-only", "nobody"],
)
def test_the_label_is_me_then_the_display_name_then_the_raw_id(fields, label):
    body = render_body(WORK, [message(1, **fields)])

    assert line_of(body) == f"[c=123 m=1 t={STAMP} from={label}] "


@pytest.mark.parametrize(
    ("label", "written"),
    [(label, written) for _, label, written in LABELS],
    ids=[name for name, _, _ in LABELS],
)
def test_inside_the_label_a_backslash_is_doubled_and_a_bracket_is_escaped(
    label, written
):
    body = render_body(WORK, [message(1, sender=label, from_id="user7")])

    assert line_of(body) == f"[c=123 m=1 t={STAMP} from={written}] "


@pytest.mark.parametrize(
    ("text", "written"),
    [(text, written) for _, text, written in TEXTS],
    ids=[name for name, _, _ in TEXTS],
)
def test_every_line_break_in_a_text_becomes_one_space(text, written):
    body = render_body(WORK, [message(1, sender="Anna", text=text)])

    assert line_of(body) == f"[c=123 m=1 t={STAMP} from=Anna] {written}"


@pytest.mark.parametrize(
    "label", [label for _, label, _ in LABELS], ids=[name for name, _, _ in LABELS]
)
@pytest.mark.parametrize(
    ("text", "written"),
    [(text, written) for _, text, written in TEXTS],
    ids=[name for name, _, _ in TEXTS],
)
def test_every_body_parses_back_to_exactly_what_was_rendered(label, text, written):
    later = AT + timedelta(seconds=89)
    messages = [
        message(501, sender=label, from_id="user7", is_mine=False, text=text),
        message(
            502,
            later,
            sender="The owner",
            from_id="user5",
            is_mine=True,
            text="Sending it now",
        ),
    ]

    parsed = parse_body(render_body(WORK, messages))

    assert parsed == ParsedEpisode(
        WORK, (cited(501, label, written), cited(502, "me", "Sending it now", later))
    )


def test_a_chat_id_and_a_message_id_may_be_negative():
    header = EpisodeHeader(chat_id=-100123, chat_name=None, kind="public_channel")

    body = render_body(
        header, [message(-7, chat_id=-100123, sender="Anna", from_id="user7")]
    )

    assert body.split("\n") == [
        "# Telegram chat -100123: (unnamed) (public_channel)",
        f"[c=-100123 m=-7 t={STAMP} from=Anna] ",
    ]


def test_a_time_is_written_to_the_second_in_utc():
    parsed = parse_body(
        render_body(WORK, [message(1, at=AT.replace(microsecond=999999))])
    )

    assert parsed.lines[0].at == AT
    assert parsed.lines[0].at.tzinfo == UTC


def test_a_time_in_another_zone_is_written_as_utc():
    zone = timezone(timedelta(hours=5, minutes=30))

    body = render_body(
        WORK, [message(1, at=datetime(2024, 3, 5, 19, 32, 11, tzinfo=zone))]
    )

    assert f" t={STAMP} " in line_of(body)


@pytest.mark.parametrize(
    ("name", "back"),
    [(name, back) for _, name, back in NAMES],
    ids=[name for name, _, _ in NAMES],
)
def test_a_chat_name_parses_back_with_the_kind_as_its_last_word(name, back):
    header = EpisodeHeader(chat_id=123, chat_name=name, kind="private_supergroup")

    parsed = parse_body(render_body(header, [message(1)]))

    assert parsed.header == EpisodeHeader(
        chat_id=123, chat_name=back, kind="private_supergroup"
    )


@pytest.mark.parametrize(
    "body", [body for _, body in MALFORMED], ids=[name for name, _ in MALFORMED]
)
def test_a_malformed_body_raises_value_error(body):
    with pytest.raises(ValueError):
        parse_body(body)


def test_a_malformed_body_is_reported_without_its_content():
    with pytest.raises(ValueError) as raised:
        parse_body(f"{GOOD_HEADER}\n{MARKER}")

    assert MARKER not in str(raised.value)
