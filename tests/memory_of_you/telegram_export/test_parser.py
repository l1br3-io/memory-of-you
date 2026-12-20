"""Tests for memory_of_you.telegram_export.parser: what it yields and what stops it."""

import builtins
import io
import json
import os
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from memory_of_you.telegram_export import (
    Chat,
    ChatKind,
    ExportError,
    Message,
    MessageKind,
    load_export,
)
from tests.memory_of_you.telegram_export import fixtures

# Planted as a chat name, a sender name and a message text: no error may carry one out.
CHAT_MARKER = "MARKER-the-chat"
SENDER_MARKER = "MARKER-the-sender"
TEXT_MARKER = "MARKER-the-text"
MARKERS = (CHAT_MARKER, SENDER_MARKER, TEXT_MARKER)

# Far past the recursion limit, which is 1000 in this interpreter.
NESTING = 100_000

# The hint column of the spec's error table, word for word.
HINTS = {
    "EXPORT_NOT_FOUND": "Point at the folder Telegram Desktop wrote",
    "EXPORT_UNREADABLE": "Check permissions",
    "EXPORT_INVALID_JSON": "Re-run the export and let it finish",
    "EXPORT_UNSUPPORTED_LAYOUT": 'Export the whole account with "Machine-readable JSON"',
    "EXPORT_SCHEMA_MISMATCH": "Report the counts; the export may come from an unsupported version",
}

# The time of every fixture entry: 1609495200, the 1st of January 2021 at 10:00 UTC.
AT = datetime(2021, 1, 1, 10, 0, tzinfo=UTC)
# A minute later, in `date_unixtime` and as the time it becomes.
A_MINUTE_LATER = "1609495260"
A_MINUTE_AFTER = AT + timedelta(minutes=1)

# The ten chat types the exporter writes, each with the kind it becomes.
DOCUMENTED_TYPES = [
    ("saved_messages", ChatKind.SAVED_MESSAGES),
    ("replies", ChatKind.REPLIES),
    ("verification_codes", ChatKind.VERIFICATION_CODES),
    ("personal_chat", ChatKind.PERSONAL_CHAT),
    ("bot_chat", ChatKind.BOT_CHAT),
    ("private_group", ChatKind.PRIVATE_GROUP),
    ("private_supergroup", ChatKind.PRIVATE_SUPERGROUP),
    ("public_supergroup", ChatKind.PUBLIC_SUPERGROUP),
    ("private_channel", ChatKind.PRIVATE_CHANNEL),
    ("public_channel", ChatKind.PUBLIC_CHANNEL),
]


def entry_with_markers(
    message_id: int = 1, date_unixtime: str = "1609495200", **fields: Any
) -> dict[str, Any]:
    """One message whose sender name and text are the markers; `fields` override or add its keys."""
    entry = fixtures.message(
        message_id,
        date_unixtime,
        sender=SENDER_MARKER,
        from_id="user5",
        text=TEXT_MARKER,
    )
    return {**entry, **fields}


def chat_with_markers(*entries: dict[str, Any], **fields: Any) -> dict[str, Any]:
    """One group chat whose name is the marker and whose messages are `entries`; `fields` override its keys."""
    chat = fixtures.chat(1, CHAT_MARKER, "private_group", list(entries))
    return {**chat, **fields}


def export_with_markers(*chats: dict[str, Any]) -> dict[str, Any]:
    """A whole-account export of the chats given, or of one chat holding the markers; the owner is user 5."""
    held = list(chats) or [chat_with_markers(entry_with_markers())]
    return fixtures.whole_account_export(chats=held, user_id=5)


def holding(document: object) -> Callable[[Path], None]:
    """Stand for the broken export whose `result.json` holds `document`."""

    def build(export_dir: Path) -> None:
        fixtures.write_document(export_dir, document)

    return build


def nothing_written(export_dir: Path) -> None:
    """No export folder at all."""


def export_folder_is_a_file(export_dir: Path) -> None:
    """The path given is a file, so no result.json can stand under it."""
    export_dir.write_text("not a folder")


def result_file_is_a_folder(export_dir: Path) -> None:
    """Something stands where result.json should be, and cannot be read as a file."""
    (export_dir / fixtures.RESULT_FILE).mkdir(parents=True)


def truncated_file(export_dir: Path) -> None:
    """An export that stops before its closing braces."""
    whole = json.dumps(export_with_markers())
    fixtures.write_text(export_dir, whole[:-4])


def deeply_nested_file(export_dir: Path) -> None:
    """JSON nested far past the recursion limit."""
    fixtures.write_text(export_dir, "[" * NESTING + "]" * NESTING)


# Every way an export fails before a message is read, each with the code it raises.
BROKEN_EXPORTS: dict[str, tuple[Callable[[Path], None], str]] = {
    "nothing-written": (nothing_written, "EXPORT_NOT_FOUND"),
    "export-folder-is-a-file": (export_folder_is_a_file, "EXPORT_NOT_FOUND"),
    "result-file-is-a-folder": (result_file_is_a_folder, "EXPORT_UNREADABLE"),
    "truncated-file": (truncated_file, "EXPORT_INVALID_JSON"),
    "deeply-nested-file": (deeply_nested_file, "EXPORT_INVALID_JSON"),
    "single-chat-export": (
        holding(fixtures.chat(1, CHAT_MARKER, "private_group", [entry_with_markers()])),
        "EXPORT_UNSUPPORTED_LAYOUT",
    ),
    "no-chats-key": (holding({}), "EXPORT_UNSUPPORTED_LAYOUT"),
    "chats-without-list": (
        holding({"chats": {"about": fixtures.ABOUT}}),
        "EXPORT_UNSUPPORTED_LAYOUT",
    ),
    "chats-list-not-a-list": (
        holding({"chats": {"list": None}}),
        "EXPORT_UNSUPPORTED_LAYOUT",
    ),
    "left-chats-without-list": (
        holding(
            {
                **fixtures.whole_account_export(chats=[]),
                "left_chats": {"about": fixtures.ABOUT},
            }
        ),
        "EXPORT_UNSUPPORTED_LAYOUT",
    ),
    "array-at-the-top-level": (holding([]), "EXPORT_UNSUPPORTED_LAYOUT"),
}


def without(key: str, holder: dict[str, Any]) -> dict[str, Any]:
    """A copy of `holder` with `key` left out."""
    return {name: value for name, value in holder.items() if name != key}


def message_of(message_id: int, at: datetime, **fields: Any) -> Message:
    """The `Message` one entry should become: the least an entry carries, then `fields`."""
    least = {
        "chat_id": 1,
        "id": message_id,
        "at": at,
        "kind": MessageKind.MESSAGE,
        "sender_id": None,
        "sender": None,
        "is_mine": None,
        "text": "",
        "reply_to": None,
        "edited_at": None,
        "forwarded_from": None,
        "media_type": None,
    }
    return Message(**{**least, **fields})


# Every shape unlike the documented export, each with the place its error names by position alone.
# Whatever is wrong carries a marker, so an error that echoed it would show it.
BAD_SHAPES: dict[str, tuple[dict[str, Any], str]] = {
    "chat-without-an-id": (
        export_with_markers(without("id", chat_with_markers(entry_with_markers()))),
        "chat 1 has no integer id",
    ),
    "chat-with-a-string-id": (
        export_with_markers(chat_with_markers(entry_with_markers(), id=CHAT_MARKER)),
        "chat 1 has no integer id",
    ),
    "chat-without-messages": (
        export_with_markers(without("messages", chat_with_markers())),
        "chat 1 has no messages list",
    ),
    "chat-whose-messages-are-not-a-list": (
        export_with_markers(chat_with_markers(messages=CHAT_MARKER)),
        "chat 1 has no messages list",
    ),
    "chat-that-is-not-an-object": (
        export_with_markers(CHAT_MARKER),
        "chat 1 is not an object",
    ),
    "message-without-an-id": (
        export_with_markers(
            chat_with_markers(
                entry_with_markers(), without("id", entry_with_markers(2))
            )
        ),
        "message 2 of chat 1 has no integer id",
    ),
    "message-with-a-string-id": (
        export_with_markers(
            chat_with_markers(
                entry_with_markers(), entry_with_markers(2, id=SENDER_MARKER)
            )
        ),
        "message 2 of chat 1 has no integer id",
    ),
    "message-without-a-type": (
        export_with_markers(chat_with_markers(without("type", entry_with_markers()))),
        "message 1 of chat 1 has no type",
    ),
    "message-without-a-date_unixtime": (
        export_with_markers(
            chat_with_markers(without("date_unixtime", entry_with_markers()))
        ),
        "message 1 of chat 1 has no date_unixtime",
    ),
    "message-whose-date-is-not-seconds": (
        export_with_markers(
            # Written over a well-formed entry: the builder itself only writes real seconds.
            chat_with_markers({**entry_with_markers(), "date_unixtime": TEXT_MARKER})
        ),
        "message 1 of chat 1 has no date_unixtime",
    ),
    "message-that-is-not-an-object": (
        export_with_markers(chat_with_markers(entry_with_markers(), TEXT_MARKER)),
        "message 2 of chat 1 is not an object",
    ),
    "two-chats-sharing-an-id": (
        export_with_markers(
            chat_with_markers(entry_with_markers()),
            chat_with_markers(entry_with_markers()),
        ),
        "chats 1 and 2 share an id",
    ),
}

# Every way an export fails: the broken files above, then the bad shapes below.
FAILED_EXPORTS: dict[str, tuple[Callable[[Path], None], str]] = {
    **BROKEN_EXPORTS,
    **{
        name: (holding(document), "EXPORT_SCHEMA_MISMATCH")
        for name, (document, _) in BAD_SHAPES.items()
    },
}


def failure_of(export_dir: Path) -> ExportError:
    """The `ExportError` that loading `export_dir` raised."""
    with pytest.raises(ExportError) as caught:
        load_export(export_dir)
    return caught.value


def test_chats_and_left_chats_load_in_file_order(tmp_path):
    fixtures.write_document(
        tmp_path,
        fixtures.whole_account_export(
            chats=[
                fixtures.chat(1, "Saved Messages", "saved_messages"),
                fixtures.chat(2, "Study group", "private_supergroup"),
            ],
            left_chats=[fixtures.chat(3, "News", "public_channel")],
        ),
    )

    export = load_export(tmp_path)

    assert export.chats == [
        Chat(1, "Saved Messages", ChatKind.SAVED_MESSAGES),
        Chat(2, "Study group", ChatKind.PRIVATE_SUPERGROUP),
        Chat(3, "News", ChatKind.PUBLIC_CHANNEL),
    ]


def test_a_null_or_absent_chat_name_is_none(tmp_path):
    absent = fixtures.chat(2, "Study group", "private_supergroup")
    del absent["name"]
    fixtures.write_document(
        tmp_path,
        fixtures.whole_account_export(
            chats=[fixtures.chat(1, None, "personal_chat"), absent]
        ),
    )

    export = load_export(tmp_path)

    assert [chat.name for chat in export.chats] == [None, None]


@pytest.mark.parametrize(
    "type_value", ["a_type_desktop_never_wrote", None], ids=["unknown", "null"]
)
def test_an_unknown_or_null_chat_type_is_unknown(tmp_path, type_value):
    fixtures.write_document(
        tmp_path,
        fixtures.whole_account_export(chats=[fixtures.chat(1, "A chat", type_value)]),
    )

    assert load_export(tmp_path).chats == [Chat(1, "A chat", ChatKind.UNKNOWN)]


@pytest.mark.parametrize(
    "value, kind", DOCUMENTED_TYPES, ids=[value for value, _ in DOCUMENTED_TYPES]
)
def test_each_documented_chat_type_is_its_kind(tmp_path, value, kind):
    fixtures.write_document(
        tmp_path,
        fixtures.whole_account_export(chats=[fixtures.chat(1, "A chat", value)]),
    )

    assert load_export(tmp_path).chats == [Chat(1, "A chat", kind)]


def test_the_owner_id_comes_from_personal_information(tmp_path):
    fixtures.write_document(
        tmp_path,
        fixtures.whole_account_export(
            chats=[fixtures.chat(1, "Saved Messages", "saved_messages")], user_id=12345
        ),
    )

    assert load_export(tmp_path).owner_id == 12345


def test_the_owner_id_is_none_without_personal_information(tmp_path):
    fixtures.write_document(
        tmp_path,
        fixtures.whole_account_export(
            chats=[fixtures.chat(1, "Saved Messages", "saved_messages")]
        ),
    )

    assert load_export(tmp_path).owner_id is None


@pytest.mark.parametrize(
    "break_export, code", list(FAILED_EXPORTS.values()), ids=list(FAILED_EXPORTS)
)
def test_each_failure_raises_its_code_with_the_hint_of_the_table(
    tmp_path, break_export, code
):
    # A path that is nothing yet, so every way of breaking it can build what it needs.
    export_dir = tmp_path / "export"
    break_export(export_dir)

    error = failure_of(export_dir)

    assert error.code == code
    assert error.hint == HINTS[code]


@pytest.mark.parametrize(
    "break_export",
    [trigger for trigger, _ in FAILED_EXPORTS.values()],
    ids=list(FAILED_EXPORTS),
)
def test_no_error_names_a_chat_a_sender_or_message_text(tmp_path, break_export):
    # The folder is named after a chat, so a message that echoed the path would show it.
    export_dir = tmp_path / CHAT_MARKER
    break_export(export_dir)

    error = failure_of(export_dir)

    for marker in MARKERS:
        assert marker not in error.message
        assert marker not in error.hint
    # Nothing of the parser's own exception travels with ours, not even chained.
    assert error.__cause__ is None
    assert error.__context__ is None


def only_result_json_may_be_opened(
    monkeypatch: pytest.MonkeyPatch, result_json: Path
) -> None:
    """From here on, any open of another file fails the test; `monkeypatch` lifts the guard at the end."""

    def guarding(real: Callable[..., Any]) -> Callable[..., Any]:
        def guarded(file: Any, *args: Any, **kwargs: Any) -> Any:
            if isinstance(file, int) or Path(os.fsdecode(file)) != result_json:
                pytest.fail(f"opened a file other than {result_json.name}: {file!r}")
            return real(file, *args, **kwargs)

        return guarded

    monkeypatch.setattr(builtins, "open", guarding(open))
    monkeypatch.setattr(io, "open", guarding(io.open))
    monkeypatch.setattr(os, "open", guarding(os.open))


def test_no_file_but_result_json_is_opened(tmp_path, monkeypatch):
    export_dir = tmp_path / "export"
    fixtures.write_document(
        export_dir,
        export_with_markers(
            chat_with_markers(
                entry_with_markers(1, file="../../../../etc/passwd"),
                entry_with_markers(2, photo="../photo.jpg"),
            )
        ),
    )
    only_result_json_may_be_opened(monkeypatch, export_dir / fixtures.RESULT_FILE)
    # The guard is proven live on every way there is to open a file, or what follows proves nothing.
    for open_elsewhere in (open, io.open, os.open):
        with pytest.raises(pytest.fail.Exception, match="other than"):
            open_elsewhere(tmp_path / "photo.jpg")

    export = load_export(export_dir)

    assert export.message_count() == 2


def test_each_entry_becomes_one_message_with_every_field(tmp_path):
    fixtures.write_document(
        tmp_path,
        export_with_markers(
            chat_with_markers(
                entry_with_markers(
                    -1000000001,
                    reply_to_message_id=-1000000005,
                    edited_unixtime="1609495800",
                    forwarded_from="MARKER-forwarded-from",
                    media_type="voice_message",
                ),
                fixtures.service(
                    7,
                    A_MINUTE_LATER,
                    actor="MARKER-the-actor",
                    actor_id="user9",
                    action="phone_call",
                ),
            )
        ),
    )

    export = load_export(tmp_path)

    assert list(export.messages(1)) == [
        message_of(
            -1000000001,
            AT,
            sender_id="user5",
            sender=SENDER_MARKER,
            is_mine=True,
            text=TEXT_MARKER,
            reply_to=-1000000005,
            edited_at=AT + timedelta(minutes=10),
            forwarded_from="MARKER-forwarded-from",
            media_type="voice_message",
        ),
        message_of(
            7,
            A_MINUTE_AFTER,
            kind=MessageKind.SERVICE,
            sender_id="user9",
            sender="MARKER-the-actor",
            is_mine=False,
            text="[service: phone_call by MARKER-the-actor]",
        ),
    ]


def test_an_entry_with_only_the_required_keys_has_nothing_else(tmp_path):
    fixtures.write_document(
        tmp_path,
        export_with_markers(
            chat_with_markers(
                {"id": 3, "type": "message", "date_unixtime": "1609495200"}
            )
        ),
    )

    assert list(load_export(tmp_path).messages(1)) == [message_of(3, AT)]


def test_at_follows_date_unixtime_whatever_date_says(tmp_path):
    fixtures.write_document(
        tmp_path,
        export_with_markers(
            chat_with_markers(entry_with_markers(1, date="1999-12-31T23:59:59"))
        ),
    )

    at = load_export(tmp_path).messages(1)[0].at

    assert at == AT
    assert at.tzinfo is UTC


def test_unknown_keys_are_ignored(tmp_path):
    document = export_with_markers(
        chat_with_markers(entry_with_markers(a_key_desktop_never_wrote=[1, 2]))
    )
    document["a_key_desktop_never_wrote"] = {"any": "value"}

    fixtures.write_document(tmp_path, document)

    assert load_export(tmp_path).message_count() == 1


def test_an_optional_key_of_another_type_reads_as_absent(tmp_path):
    document = export_with_markers(
        chat_with_markers(
            {
                **entry_with_markers(
                    1,
                    from_id=5,
                    reply_to_message_id="7",
                    edited_unixtime="soon",
                    forwarded_from=3,
                    media_type=[],
                ),
                # "from" is a keyword here, so it cannot come through `fields`.
                "from": [SENDER_MARKER],
            },
            name=5,
        )
    )
    document["personal_information"]["user_id"] = "5"

    fixtures.write_document(tmp_path, document)

    export = load_export(tmp_path)

    assert export.owner_id is None
    assert export.chats[0].name is None
    assert list(export.messages(1)) == [message_of(1, AT, text=TEXT_MARKER)]


@pytest.mark.parametrize(
    "document, where", list(BAD_SHAPES.values()), ids=list(BAD_SHAPES)
)
def test_a_bad_shape_names_the_place_it_stopped_at(tmp_path, document, where):
    fixtures.write_document(tmp_path, document)

    assert where in failure_of(tmp_path).message


@pytest.mark.parametrize("type_value", ["screenshot", "unsupported"])
def test_a_type_other_than_message_or_service_is_unsupported(tmp_path, type_value):
    fixtures.write_document(
        tmp_path,
        export_with_markers(chat_with_markers(entry_with_markers(1, type=type_value))),
    )

    export = load_export(tmp_path)

    assert list(export.messages(1)) == [
        message_of(
            1, AT, kind=MessageKind.UNSUPPORTED, text="[unsupported message type]"
        )
    ]
    assert export.message_count() == 1


def test_an_unsupported_entry_with_only_an_id_and_a_type_parses_like_any_other(
    tmp_path,
):
    # The exporter writes an unsupported entry as exactly this, so it carries no time.
    fixtures.write_document(
        tmp_path,
        export_with_markers(
            chat_with_markers(
                entry_with_markers(1),
                {"id": 4, "type": "unsupported"},
                entry_with_markers(2, A_MINUTE_LATER),
            )
        ),
    )

    export = load_export(tmp_path)

    # An entry with no time comes after every timed one, whatever its place in the file.
    sent_by_the_marker = {
        "sender_id": "user5",
        "sender": SENDER_MARKER,
        "is_mine": True,
        "text": TEXT_MARKER,
    }
    assert list(export.messages(1)) == [
        message_of(1, AT, **sent_by_the_marker),
        message_of(2, A_MINUTE_AFTER, **sent_by_the_marker),
        message_of(
            4, None, kind=MessageKind.UNSUPPORTED, text="[unsupported message type]"
        ),
    ]
    assert export.message_count() == 3


def test_messages_come_back_in_ascending_order_whatever_the_file_says(tmp_path):
    # Newest first, and for one time the higher id first: the reverse of what comes back.
    fixtures.write_document(
        tmp_path,
        export_with_markers(
            chat_with_markers(
                entry_with_markers(3, A_MINUTE_LATER),
                entry_with_markers(2, A_MINUTE_LATER),
                entry_with_markers(1, "1609495200"),
            )
        ),
    )

    messages = load_export(tmp_path).messages(1)

    assert [(message.at, message.id) for message in messages] == [
        (AT, 1),
        (A_MINUTE_AFTER, 2),
        (A_MINUTE_AFTER, 3),
    ]


def test_a_chat_the_export_does_not_hold_has_no_messages(tmp_path):
    fixtures.write_document(tmp_path, export_with_markers())

    assert list(load_export(tmp_path).messages(99)) == []


def test_repeated_ids_are_kept_and_counted_per_chat(tmp_path):
    fixtures.write_document(
        tmp_path,
        export_with_markers(
            chat_with_markers(
                entry_with_markers(5), entry_with_markers(5), entry_with_markers(6)
            ),
            chat_with_markers(entry_with_markers(1), id=2),
        ),
    )

    export = load_export(tmp_path)

    assert [message.id for message in export.messages(1)] == [5, 5, 6]
    assert export.duplicate_id_counts() == {1: 1}


def test_message_count_covers_the_left_chats_too(tmp_path):
    fixtures.write_document(
        tmp_path,
        fixtures.whole_account_export(
            chats=[chat_with_markers(entry_with_markers(1), entry_with_markers(2))],
            left_chats=[chat_with_markers(entry_with_markers(1), id=3)],
            user_id=5,
        ),
    )

    export = load_export(tmp_path)

    assert export.message_count() == 3
    assert [(message.chat_id, message.id) for message in export.messages(3)] == [(3, 1)]


# The owner of every export built from the markers is user 5, so these are the
# sender ids an entry of it can carry, and what each says about whose it is.
OWNERSHIP = [
    ("user5", True),
    ("user7", False),
    ("user50", False),
    ("channel5", False),
    ("chat5", False),
    (5, None),
]


@pytest.mark.parametrize(
    "from_id, is_mine", OWNERSHIP, ids=[str(from_id) for from_id, _ in OWNERSHIP]
)
def test_is_mine_is_true_only_for_the_owners_own_id(tmp_path, from_id, is_mine):
    fixtures.write_document(
        tmp_path,
        export_with_markers(chat_with_markers(entry_with_markers(1, from_id=from_id))),
    )

    assert load_export(tmp_path).messages(1)[0].is_mine is is_mine


@pytest.mark.parametrize(
    "actor_id, is_mine", [("user5", True), ("user7", False)], ids=["owner", "other"]
)
def test_a_service_entry_is_the_owners_when_its_actor_id_is(
    tmp_path, actor_id, is_mine
):
    fixtures.write_document(
        tmp_path,
        export_with_markers(
            chat_with_markers(
                fixtures.service(
                    1, "1609495200", actor=SENDER_MARKER, actor_id=actor_id
                )
            )
        ),
    )

    assert load_export(tmp_path).messages(1)[0].is_mine is is_mine


def test_no_message_is_anyones_when_the_export_carries_no_owner_id(tmp_path):
    document = without(
        "personal_information",
        export_with_markers(
            chat_with_markers(
                entry_with_markers(1),
                entry_with_markers(2, from_id="user7"),
                {"id": 3, "type": "unsupported"},
            )
        ),
    )

    fixtures.write_document(tmp_path, document)

    assert [message.is_mine for message in load_export(tmp_path).messages(1)] == [
        None,
        None,
        None,
    ]


def test_an_entry_without_a_sender_id_is_nobodys_even_with_an_owner(tmp_path):
    fixtures.write_document(
        tmp_path,
        export_with_markers(
            chat_with_markers(
                {"id": 3, "type": "message", "date_unixtime": "1609495200"}
            )
        ),
    )

    assert load_export(tmp_path).messages(1)[0].is_mine is None
