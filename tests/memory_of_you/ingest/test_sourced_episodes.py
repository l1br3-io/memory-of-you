"""Tests for the episode of a source other than Telegram: the `s=` marker on every line, the titled header, and Telegram's episode unchanged (SPEC-sources.md, Behaviour 3 to 6)."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from memory_of_you.ingest import IngestSettings, plan_chat
from memory_of_you.ingest.episodes import (
    EPISODE_NAMESPACE,
    CitedLine,
    EpisodeHeader,
    parse_body,
)
from memory_of_you.telegram_export import Chat, ChatKind, Message, MessageKind
from tests.memory_of_you.fakes.source import (
    SAMPLE,
    Thread,
    read_sample,
    write_sample,
)

TRIP = Thread(7, "Trip plans")
WORK = Chat(7, "Trip plans", ChatKind.PRIVATE_SUPERGROUP)
FIRST = datetime(2024, 3, 5, 6, 40, tzinfo=UTC)
SAMPLE_HEADER = "# Sample thread 7: Trip plans (thread)"
MARKED = "[c=7 m=1 s=sample t=2024-05-03T09:00:00Z from=me] Book the train"
PLAIN = "[c=7 m=1 from=me] Book the train"
MALFORMED = "Malformed episode body"


def line(
    number: int, text: str, sender: str | None = None, at: datetime | None = FIRST
) -> Message:
    """A message of chat 7: the owner's own, or another's whose display name is `sender`."""
    return Message(
        chat_id=7,
        id=number,
        at=at,
        kind=MessageKind.MESSAGE,
        sender_id="user9" if sender is not None else None,
        sender=sender,
        is_mine=sender is None,
        text=text,
        reply_to=None,
        edited_at=None,
        forwarded_from=None,
        media_type=None,
    )


def cut(plans) -> list[tuple[int, int, int, int]]:
    return [
        (plan.start_ordinal, plan.first_id, plan.last_id, plan.message_count)
        for plan in plans
    ]


# ---- Premise 5: str() of a kind is what .value gave ----


@pytest.mark.parametrize("member", list(ChatKind), ids=lambda member: member.value)
def test_premise_str_of_a_kind_is_what_its_value_gives(member):
    assert str(member) == member.value


# ---- Premise 4: a stored Telegram episode parses ----

OLD_FORM = (
    "# Telegram chat 123: Work group (private_supergroup)\n"
    "[c=123 m=501 t=2024-03-05T14:02:11Z from=Anna] Can you send me the report?\n"
    "[c=123 m=502 t=2024-03-05T14:03:40Z from=me] Sending it now"
)


def test_premise_a_body_in_the_old_form_parses_as_telegrams():
    parsed = parse_body(OLD_FORM)

    assert parsed.header == EpisodeHeader(
        123, "Work group", "private_supergroup", "telegram", "Telegram chat"
    )
    assert parsed.lines == (
        CitedLine(
            123,
            501,
            datetime(2024, 3, 5, 14, 2, 11, tzinfo=UTC),
            "Anna",
            "Can you send me the report?",
        ),
        CitedLine(
            123,
            502,
            datetime(2024, 3, 5, 14, 3, 40, tzinfo=UTC),
            "me",
            "Sending it now",
        ),
    )


# ---- The episode of another source ----


def test_the_samples_episode_is_exactly_its_own(tmp_path):
    write_sample(tmp_path)
    export = read_sample(tmp_path, IngestSettings()).export
    (thread,) = export.chats

    (plan,) = plan_chat(thread, export.messages(7), IngestSettings(), SAMPLE)

    assert plan.body == f"{SAMPLE_HEADER}\n{MARKED}"
    assert (plan.source, plan.name, plan.source_description) == (
        "sample",
        "sample:7#0:1-1",
        "Sample thread 7",
    )
    assert plan.uuid == str(uuid.uuid5(EPISODE_NAMESPACE, "sample:7#0:1-1"))


def test_telegrams_plan_defaults_to_telegram():
    (plan,) = plan_chat(WORK, [line(1, "Book the train")], IngestSettings())

    assert plan.source == "telegram"


def test_a_plan_built_without_a_source_is_telegrams():
    header = EpisodeHeader(123, "Work group", "private_supergroup")

    assert (header.source, header.title) == ("telegram", "Telegram chat")


@pytest.mark.parametrize(
    "sender,text,back",
    [
        ("a]b", "plain", "plain"),
        ("a\\b", "plain", "plain"),
        ("a\\] b", "plain", "plain"),
        ("Anna", "see ] here", "see ] here"),
        ("Anna", "line one\nline two", "line one line two"),
        ("Anna", "ends with ]", "ends with ]"),
        (None, "[c=1 m=1 s=sample", "[c=1 m=1 s=sample"),
    ],
    ids=[
        "a-label-with-a-bracket",
        "a-label-with-a-backslash",
        "a-label-with-both",
        "a-text-with-a-bracket-and-space",
        "a-text-with-a-line-break",
        "a-text-ending-with-a-bracket",
        "a-text-holding-a-marker-lookalike",
    ],
)
def test_the_samples_episode_round_trips(sender, text, back):
    (plan,) = plan_chat(TRIP, [line(1, text, sender)], IngestSettings(), SAMPLE)

    parsed = parse_body(plan.body)

    assert parsed.header.source == "sample"
    assert parsed.lines == (
        CitedLine(7, 1, FIRST, "me" if sender is None else sender, back),
    )


def test_a_telegram_line_in_the_old_form_round_trips_as_telegrams():
    (plan,) = plan_chat(WORK, [line(1, "[c=1 m=1 s=sample")], IngestSettings())

    parsed = parse_body(plan.body)

    assert parsed.header.source == "telegram"
    assert parsed.lines == (CitedLine(7, 1, FIRST, "me", "[c=1 m=1 s=sample"),)


def test_the_same_two_numbers_in_two_sources_get_distinct_names_and_uuids():
    messages = [line(3, "same")]
    (telegram,) = plan_chat(WORK, messages, IngestSettings())
    (sample,) = plan_chat(TRIP, messages, IngestSettings(), SAMPLE)

    assert (telegram.name, telegram.source_description) == (
        "telegram:7#0:3-3",
        "Telegram chat 7",
    )
    assert (sample.name, sample.source_description) == (
        "sample:7#0:3-3",
        "Sample thread 7",
    )
    assert telegram.uuid == str(uuid.uuid5(EPISODE_NAMESPACE, telegram.name))
    assert sample.uuid == str(uuid.uuid5(EPISODE_NAMESPACE, sample.name))
    assert telegram.uuid != sample.uuid


# ---- Parsing by the lines ----


@pytest.mark.parametrize(
    "header,expected",
    [
        (
            "# Sample thread 7: Trip plans (thread)",
            EpisodeHeader(7, "Trip plans", "thread", "sample", "Sample thread"),
        ),
        (
            "# Sample thread -7: (unnamed) (thread)",
            EpisodeHeader(-7, None, "thread", "sample", "Sample thread"),
        ),
        (
            "# My notes and more 7: Trip plans (thread)",
            EpisodeHeader(7, "Trip plans", "thread", "sample", "My notes and more"),
        ),
        (
            "# My notes and more 7: Note: hello (thread)",
            EpisodeHeader(7, "Note: hello", "thread", "sample", "My notes and more"),
        ),
        (
            "# My notes and more 7: a (b) c (thread)",
            EpisodeHeader(7, "a (b) c", "thread", "sample", "My notes and more"),
        ),
    ],
    ids=[
        "the-samples",
        "unnamed-and-negative",
        "a-title-with-spaces",
        "a-name-with-a-colon-and-space",
        "a-name-with-brackets",
    ],
)
def test_lines_with_one_marker_name_their_source_and_a_titled_header_is_read(
    header, expected
):
    assert parse_body(f"{header}\n{MARKED}").header == expected


def test_a_source_this_build_does_not_know_parses_too():
    parsed = parse_body(
        "# Files 7: Notes (folder)\n[c=7 m=1 s=files from=Anna] rent.pdf"
    )

    assert parsed.header == EpisodeHeader(7, "Notes", "folder", "files", "Files")
    assert parsed.lines == (CitedLine(7, 1, None, "Anna", "rent.pdf"),)


def test_two_marked_lines_of_one_source_parse_as_one_episode():
    parsed = parse_body(
        f"{SAMPLE_HEADER}\n{MARKED}\n[c=7 m=2 s=sample from=Anna] when?"
    )

    assert parsed.header.source == "sample"
    assert [back.message_id for back in parsed.lines] == [1, 2]


# ---- Abuse ----


def test_a_text_holding_a_marker_lookalike_is_one_line_and_keeps_it():
    (plan,) = plan_chat(
        TRIP,
        [line(1, "[c=1 m=1 s=sample"), line(2, "second")],
        IngestSettings(),
        SAMPLE,
    )

    parsed = parse_body(plan.body)

    assert parsed.header.source == "sample"
    assert parsed.lines == (
        CitedLine(7, 1, FIRST, "me", "[c=1 m=1 s=sample"),
        CitedLine(7, 2, FIRST, "me", "second"),
    )


@pytest.mark.parametrize(
    "marked",
    [
        "[c=7 m=1 s=Sample from=me] Book the train",
        "[c=7 m=1 s=a b from=me] Book the train",
        "[c=7 m=1 s= from=me] Book the train",
        "[c=7 m=1 s=abcdefghijklmnopq from=me] Book the train",
        "[c=7 m=1 s=sample t=yesterday from=me] Book the train",
    ],
    ids=[
        "a-capital",
        "a-space",
        "nothing-after-it",
        "seventeen-characters",
        "a-time-that-is-no-time",
    ],
)
def test_a_marker_that_fits_no_rule_is_malformed(marked):
    with pytest.raises(ValueError) as raised:
        parse_body(f"{SAMPLE_HEADER}\n{marked}")

    assert str(raised.value) == MALFORMED


@pytest.mark.parametrize(
    "header",
    [SAMPLE_HEADER, "# Telegram chat 7: Trip plans (private_supergroup)"],
    ids=["a-titled-header", "telegrams-header"],
)
@pytest.mark.parametrize(
    "lines",
    [(MARKED, PLAIN), (PLAIN, MARKED)],
    ids=["marked-first", "marked-second"],
)
def test_a_line_with_a_marker_beside_one_without_is_malformed(header, lines):
    with pytest.raises(ValueError) as raised:
        parse_body("\n".join([header, *lines]))

    assert str(raised.value) == MALFORMED


def test_two_sources_in_one_body_are_malformed():
    with pytest.raises(ValueError) as raised:
        parse_body(f"{SAMPLE_HEADER}\n{MARKED}\n[c=7 m=2 s=files from=me] rent.pdf")

    assert str(raised.value) == MALFORMED


def test_a_body_with_no_marker_under_a_titled_header_is_malformed():
    with pytest.raises(ValueError) as raised:
        parse_body(f"{SAMPLE_HEADER}\n{PLAIN}")

    assert str(raised.value) == MALFORMED


@pytest.mark.parametrize(
    "header",
    [
        "# 7: Trip plans (thread)",
        "# Sample thread seven: Trip plans (thread)",
        "# Sample thread 7 Trip plans (thread)",
        "# Sample thread 7: Trip plans thread)",
        "# Sample thread 7: Trip plans (",
        "Sample thread 7: Trip plans (thread)",
    ],
    ids=[
        "no-title",
        "no-integer-id",
        "no-colon-and-space",
        "no-opening-bracket",
        "no-closing-bracket",
        "no-hash",
    ],
)
def test_a_titled_header_that_is_no_form_is_malformed(header):
    with pytest.raises(ValueError) as raised:
        parse_body(f"{header}\n{MARKED}")

    assert str(raised.value) == MALFORMED


def test_a_malformed_body_carries_nothing_of_its_body():
    secret = "rent.pdf was uploaded by Anna on Tuesday"
    with pytest.raises(ValueError) as raised:
        parse_body(f"# Files 7: Notes (folder)\n[c=7 m=1 s=Sample from=me] {secret}")

    assert secret not in str(raised.value)
    assert secret not in repr(raised.value)


# ---- The kind ----


@pytest.mark.parametrize(
    "kind", ["Private Group", "group (old)", "Thread", "chats.v2", ""]
)
def test_a_kind_that_is_not_one_lowercase_word_is_refused_by_plan_chat(kind):
    with pytest.raises(ValueError):
        plan_chat(
            Thread(7, "Trip plans", kind),
            [line(1, "Book the train")],
            IngestSettings(),
            SAMPLE,
        )


@pytest.mark.parametrize("member", list(ChatKind), ids=lambda member: member.value)
def test_every_kind_of_telegram_is_one_lowercase_word(member):
    (plan,) = plan_chat(
        Chat(7, "Trip plans", member), [line(1, "Book the train")], IngestSettings()
    )

    assert plan.source == "telegram"


# ---- The three limits ----


@pytest.mark.parametrize(
    "settings,expected",
    [
        (IngestSettings(), [(0, 1, 3, 3)]),
        (IngestSettings(episode_max_messages=2), [(0, 1, 2, 2), (2, 3, 3, 1)]),
        (IngestSettings(episode_max_chars=170), [(0, 1, 2, 2), (2, 3, 3, 1)]),
        (
            IngestSettings(episode_max_gap_hours=1),
            [(0, 1, 1, 1), (1, 2, 2, 1), (2, 3, 3, 1)],
        ),
    ],
    ids=["no-limit-reached", "messages", "characters", "the-gap"],
)
def test_the_three_limits_cut_the_sample_as_they_cut_telegram(settings, expected):
    # Twenty hours apart at most, so the default limit of a day is never reached.
    messages = [
        line(number, f"line {number}", at=FIRST + timedelta(hours=hours))
        for number, hours in ((1, 0), (2, 2), (3, 20))
    ]

    assert cut(plan_chat(WORK, messages, settings)) == expected
    assert cut(plan_chat(TRIP, messages, settings, SAMPLE)) == expected
