"""Tests for memory_of_you.ingest.episodes and its settings: the episode body, rendered and parsed exactly, and a chat planned into episodes."""

import hashlib
import uuid
from datetime import UTC, datetime, timedelta, timezone
from itertools import pairwise

import pytest

from memory_of_you.ingest import (
    CitedLine,
    EpisodeHeader,
    EpisodePlan,
    IngestSettings,
    ParsedEpisode,
    parse_body,
    plan_chat,
)
from memory_of_you.ingest.episodes import EPISODE_NAMESPACE, render_body
from memory_of_you.telegram_export import Chat, ChatKind, Message, MessageKind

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
    ("an-empty-time", f"{GOOD_HEADER}\n[c=123 m=501 t= from=Anna] text"),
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


# ---- A message without a time, and a name with a line break ----

UNSUPPORTED = "[unsupported message type]"


def untimed(message_id: int) -> Message:
    """An unsupported entry as the parser hands it over: an id, no time, no sender and the placeholder."""
    return Message(
        chat_id=123,
        id=message_id,
        at=None,
        kind=MessageKind.UNSUPPORTED,
        sender_id=None,
        sender=None,
        is_mine=None,
        text=UNSUPPORTED,
        reply_to=None,
        edited_at=None,
        forwarded_from=None,
        media_type=None,
    )


def test_a_message_with_no_time_is_written_without_a_time_and_reads_back_as_none():
    body = render_body(WORK, [untimed(9)])

    assert body == f"{GOOD_HEADER}\n[c=123 m=9 from=] {UNSUPPORTED}"
    assert parse_body(body) == ParsedEpisode(
        WORK,
        (CitedLine(chat_id=123, message_id=9, at=None, sender="", text=UNSUPPORTED),),
    )


@pytest.mark.parametrize(
    ("breaks", "written"),
    [("\n", "Work group"), ("\r\n", "Work group"), ("\r", "Work group")],
    ids=["newline", "windows", "carriage-return"],
)
def test_every_line_break_in_a_chat_name_becomes_one_space(breaks, written):
    header = EpisodeHeader(
        chat_id=123, chat_name=f"Work{breaks}group", kind="private_supergroup"
    )

    body = render_body(header, [message(1)])

    assert body.split("\n") == [
        f"# Telegram chat 123: {written} (private_supergroup)",
        f"[c=123 m=1 t={STAMP} from=] ",
    ]
    assert parse_body(body).header.chat_name == written


# ---- A chat planned into episodes ----

CHAT = Chat(id=123, name="Work group", kind=ChatKind.PRIVATE_SUPERGROUP)
CHANNEL = Chat(id=-100, name=None, kind=ChatKind.PUBLIC_CHANNEL)
HOUR = timedelta(hours=1)
DAY = 24 * HOUR
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
LONG_NUMBERS = (40, 117, 180, 231)
INGEST_VARIABLES = (
    "MOY_JOURNAL_PATH",
    "MOY_EPISODE_MAX_MESSAGES",
    "MOY_EPISODE_MAX_CHARS",
    "MOY_EPISODE_MAX_GAP_HOURS",
    "MOY_MAX_ATTEMPTS",
)


@pytest.fixture(autouse=True)
def no_ingest_variables(monkeypatch):
    """No variable of this module leaks in from the shell."""
    for name in INGEST_VARIABLES:
        monkeypatch.delenv(name, raising=False)


def ingest_settings(**overrides) -> IngestSettings:
    """The ingest settings with their defaults, and `overrides` on top."""
    return IngestSettings(**overrides)


def timed(message_id: int, minutes: int = 0, text: str = "short") -> Message:
    """A message `minutes` after the first one of its chat, from Anna."""
    return message(
        message_id,
        AT + timedelta(minutes=minutes),
        sender="Anna",
        from_id="user7",
        text=text,
    )


def ids_of(plans: list[EpisodePlan]) -> list[list[int]]:
    """The message ids of each episode, read back from its body."""
    return [[line.message_id for line in parse_body(plan.body).lines] for plan in plans]


RUN = 37  # messages between two long gaps


def synthetic_messages(count: int) -> list[Message]:
    """Messages in runs of 37, a day and a minute apart: short texts until the message limit cuts, then long ones until the character limit does, with four far too long."""
    messages = []
    at = AT
    for number in range(1, count + 1):
        at += timedelta(minutes=1441 if number % RUN == 1 and number > 1 else 1)
        position = (number - 1) % RUN
        length = 5000 if number in LONG_NUMBERS else 400 if position >= 21 else 20
        messages.append(
            message(number, at, sender="Anna", from_id="user7", text="x" * length)
        )
    return messages


def test_250_synthetic_messages_land_each_in_exactly_one_episode_inside_the_limits():
    messages = synthetic_messages(250)
    line_lengths = {m.id: len(line_of(render_body(WORK, [m]))) for m in messages}

    plans = plan_chat(CHAT, messages, ingest_settings())

    assert sum(plan.message_count for plan in plans) == 250
    assert [number for episode in ids_of(plans) for number in episode] == list(
        range(1, 251)
    )
    for alone in LONG_NUMBERS:
        assert [alone] in ids_of(plans)
    assert plans[0].start_ordinal == 0
    ended_by = {"messages": 0, "gap": 0, "characters": 0}
    for plan, following in pairwise(plans):
        # Within the limits, except a lone long message.
        assert plan.message_count <= 20
        assert len(plan.body) <= 4000 or plan.message_count == 1
        # Contiguous: nothing is left out or planned twice.
        assert following.start_ordinal == plan.start_ordinal + plan.message_count
        times = [line.at for line in parse_body(plan.body).lines if line.at is not None]
        assert all(later - earlier <= DAY for earlier, later in pairwise(times))
        # It ended for one of its three reasons, never early.
        if plan.message_count == 20:
            ended_by["messages"] += 1
            continue
        next_at = parse_body(following.body).lines[0].at
        if times and next_at is not None and next_at - times[-1] > DAY:
            ended_by["gap"] += 1
            continue
        assert len(plan.body) + 1 + line_lengths[following.first_id] > 4000
        ended_by["characters"] += 1
    assert all(ended_by.values()), ended_by


def test_an_episode_holds_at_most_the_message_limit():
    messages = [timed(number, number) for number in range(1, 22)]

    plans = plan_chat(CHAT, messages, ingest_settings())

    assert ids_of(plans) == [list(range(1, 21)), [21]]
    assert [plan.start_ordinal for plan in plans] == [0, 20]


def test_an_episode_ends_before_the_line_that_would_exceed_the_character_limit():
    messages = [timed(number, number, "x" * 100) for number in range(1, 6)]
    header_length = len(render_body(WORK, []))
    # The header and two of these lines fill the limit exactly.
    limit = header_length + sum(
        len(line_of(render_body(WORK, [item]))) + 1 for item in messages[:2]
    )

    plans = plan_chat(CHAT, messages, ingest_settings(episode_max_chars=limit))

    assert ids_of(plans) == [[1, 2], [3, 4], [5]]
    assert [len(plan.body) for plan in plans] == [
        limit,
        limit,
        limit - len(line_of(render_body(WORK, [messages[3]]))) - 1,
    ]


def test_a_gap_over_the_limit_ends_an_episode_and_one_at_the_limit_does_not():
    messages = [
        timed(1, 0),
        timed(2, 23 * 60),
        timed(3, 47 * 60),  # exactly 24 hours after the second
        message(
            4, AT + 71 * HOUR + timedelta(seconds=1), sender="Anna", from_id="user7"
        ),
    ]

    plans = plan_chat(CHAT, messages, ingest_settings())

    assert ids_of(plans) == [[1, 2, 3], [4]]


@pytest.mark.parametrize(
    ("order", "expected"),
    [
        (["long", "first", "second"], [[9], [1, 2]]),
        (["first", "long", "second"], [[1], [9], [2]]),
        (["first", "second", "long"], [[1, 2], [9]]),
    ],
    ids=["first", "middle", "last"],
)
def test_a_message_longer_than_the_character_limit_is_an_episode_by_itself(
    order, expected
):
    kinds = {
        "first": timed(1, 0),
        "second": timed(2, 30),
        "long": timed(9, 15, "x" * 5000),
    }

    plans = plan_chat(CHAT, [kinds[kind] for kind in order], ingest_settings())

    assert ids_of(plans) == expected
    (long_plan,) = [plan for plan in plans if plan.first_id == 9]
    assert len(long_plan.body) > 4000


def test_an_episode_ends_at_the_end_of_the_chat_and_no_message_is_split():
    header_length = len(render_body(WORK, []))
    bare_length = len(line_of(render_body(WORK, [timed(1, 0, "")])))
    # The longest text whose line, with the header, fills an episode exactly.
    alone = 4000 - header_length - 1 - bare_length
    messages = [timed(1, 0, "x" * alone), timed(2, 1), timed(3, 2)]

    plans = plan_chat(CHAT, messages, ingest_settings())

    assert ids_of(plans) == [[1], [2, 3]]
    assert len(plans[0].body) == 4000
    assert parse_body(plans[0].body).lines[0].text == "x" * alone


def test_a_chat_with_no_messages_is_planned_into_no_episodes():
    assert plan_chat(CHAT, [], ingest_settings()) == []


def test_an_episode_is_named_by_its_chat_its_start_and_its_first_and_last_message():
    messages = [timed(number, number) for number in range(1, 22)]

    plans = plan_chat(CHAT, messages, ingest_settings())

    assert [
        (plan.name, plan.chat_id, plan.start_ordinal, plan.first_id, plan.last_id)
        for plan in plans
    ] == [
        ("telegram:123#0:1-20", 123, 0, 1, 20),
        ("telegram:123#20:21-21", 123, 20, 21, 21),
    ]


def test_the_uuid_is_uuid5_of_the_name_under_the_episode_namespace():
    messages = [timed(1, 0), timed(2, 30 * 60)]  # a 30 hour gap: two episodes

    plans = plan_chat(CHAT, messages, ingest_settings())

    assert len(plans) == 2
    for plan in plans:
        assert plan.uuid == str(uuid.uuid5(EPISODE_NAMESPACE, plan.name))
        assert uuid.UUID(plan.uuid).version == 5


def test_the_same_messages_give_the_same_plan():
    messages = synthetic_messages(40)

    assert plan_chat(CHAT, messages, ingest_settings()) == plan_chat(
        CHAT, list(messages), ingest_settings()
    )


def test_a_chat_that_repeats_a_message_id_yields_distinct_uuids():
    messages = [timed(5, 0), timed(5, 1), timed(5, 2)]

    plans = plan_chat(CHAT, messages, ingest_settings(episode_max_messages=1))

    assert [plan.name for plan in plans] == [
        "telegram:123#0:5-5",
        "telegram:123#1:5-5",
        "telegram:123#2:5-5",
    ]
    assert len({plan.uuid for plan in plans}) == 3


def test_negative_ids_are_written_into_the_name_as_they_are():
    messages = [
        message(-7, chat_id=-100, sender="Anna", from_id="user7"),
        message(-5, AT + HOUR, chat_id=-100, sender="Anna", from_id="user7"),
    ]

    (plan,) = plan_chat(CHANNEL, messages, ingest_settings())

    assert plan.name == "telegram:-100#0:-7--5"


def test_a_plan_carries_its_body_its_hash_its_reference_time_and_its_source():
    zone = timezone(timedelta(hours=5))
    messages = [
        message(
            1,
            datetime(2024, 3, 5, 19, 3, 11, tzinfo=zone),
            sender="Anna",
            from_id="user7",
            text="First",
        ),
        message(2, AT + HOUR, sender="Anna", from_id="user7", text="Second"),
    ]

    (plan,) = plan_chat(CHAT, messages, ingest_settings())

    assert plan.message_count == 2
    assert plan.body == render_body(WORK, messages)
    assert plan.body_hash == hashlib.sha256(plan.body.encode("utf-8")).hexdigest()
    assert plan.reference_time == datetime(2024, 3, 5, 14, 3, 11, tzinfo=UTC)
    assert plan.source_description == "Telegram chat 123"


def test_a_message_with_no_time_joins_the_episode_in_progress_with_no_gap_cut():
    messages = [timed(1, 0), timed(2, 100 * 60), untimed(3)]  # 100 hours apart

    plans = plan_chat(CHAT, messages, ingest_settings())

    assert ids_of(plans) == [[1], [2, 3]]
    assert plans[1].reference_time == AT + 100 * HOUR


def test_a_message_with_no_time_begins_a_new_episode_when_the_message_limit_is_reached():
    messages = [timed(number, number) for number in range(1, 21)] + [untimed(21)]

    plans = plan_chat(CHAT, messages, ingest_settings())

    assert ids_of(plans) == [list(range(1, 21)), [21]]
    assert plans[1].reference_time == EPOCH


@pytest.mark.parametrize("extra", [0, 1], ids=["exactly-full", "one-over"])
def test_a_message_with_no_time_begins_a_new_episode_only_when_the_episode_is_full(
    extra,
):
    header_length = len(render_body(WORK, []))
    untimed_length = len(line_of(render_body(WORK, [untimed(2)])))
    bare_length = len(line_of(render_body(WORK, [timed(1, 0, "")])))
    # The first message and the untimed line fill the limit exactly, or go one over.
    text = "x" * (3998 - header_length - untimed_length - bare_length + extra)
    messages = [timed(1, 0, text), untimed(2)]

    plans = plan_chat(CHAT, messages, ingest_settings())

    assert ids_of(plans) == ([[1, 2]] if extra == 0 else [[1], [2]])
    assert plans[-1].reference_time == (AT if extra == 0 else EPOCH)


def test_an_episodes_reference_time_is_its_first_timed_messages():
    messages = [untimed(1), untimed(2), timed(3, 5)]

    (plan,) = plan_chat(CHAT, messages, ingest_settings())

    assert plan.reference_time == AT + timedelta(minutes=5)


def test_a_chat_name_with_a_line_break_is_written_with_a_space_in_its_episodes():
    chat = Chat(id=123, name="Work\ngroup", kind=ChatKind.PRIVATE_SUPERGROUP)

    (plan,) = plan_chat(chat, [timed(1)], ingest_settings())

    assert (
        plan.body
        == f"# Telegram chat 123: Work group (private_supergroup)\n[c=123 m=1 t={STAMP} from=Anna] short"
    )


# ---- The settings ----

LIMITS = (
    "episode_max_messages",
    "episode_max_chars",
    "episode_max_gap_hours",
    "max_attempts",
)


def test_the_settings_carry_their_five_fields_with_the_spec_s_defaults(tmp_path):
    taken = IngestSettings(data_dir=tmp_path)

    assert taken.journal_path is None
    assert taken.journal_file == tmp_path / "ingest.db"
    assert [getattr(taken, name) for name in LIMITS] == [20, 4000, 24, 3]
    # The graph's, inherited.
    assert taken.llm_model == "deepseek-r1:7b"
    assert taken.graph_file == tmp_path / "graph.rl"


def test_a_configured_journal_path_is_kept_and_the_limits_come_from_the_environment(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("MOY_JOURNAL_PATH", str(tmp_path / "elsewhere.db"))
    monkeypatch.setenv("MOY_EPISODE_MAX_MESSAGES", "7")
    monkeypatch.setenv("MOY_EPISODE_MAX_CHARS", "900")
    monkeypatch.setenv("MOY_EPISODE_MAX_GAP_HOURS", "6")
    monkeypatch.setenv("MOY_MAX_ATTEMPTS", "1")

    taken = IngestSettings(data_dir=tmp_path)
    given = IngestSettings(data_dir=tmp_path, journal_path=tmp_path / "given.db")

    assert taken.journal_file == tmp_path / "elsewhere.db"
    assert given.journal_file == tmp_path / "given.db"
    assert [getattr(taken, name) for name in LIMITS] == [7, 900, 6, 1]
