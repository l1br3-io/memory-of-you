"""Tests for memory_of_you.telegram_export.parser: the entry point and the failures that stop it."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from memory_of_you.telegram_export import Chat, ChatKind, ExportError, load_export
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
}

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


def entry_with_markers() -> dict[str, Any]:
    """One message whose sender name and text are the markers."""
    return fixtures.message(
        1, "1609495200", sender=SENDER_MARKER, from_id="user5", text=TEXT_MARKER
    )


def export_with_markers() -> dict[str, Any]:
    """A whole-account export whose chat name, sender name and message text are the markers."""
    chat_with_markers = fixtures.chat(
        1, CHAT_MARKER, "private_group", [entry_with_markers()]
    )
    return fixtures.whole_account_export(chats=[chat_with_markers], user_id=5)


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
    "break_export, code", list(BROKEN_EXPORTS.values()), ids=list(BROKEN_EXPORTS)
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
    [trigger for trigger, _ in BROKEN_EXPORTS.values()],
    ids=list(BROKEN_EXPORTS),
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
