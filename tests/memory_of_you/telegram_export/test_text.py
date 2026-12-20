"""Tests for memory_of_you.telegram_export.text: what an entry says, as one plain string."""

from pathlib import Path
from typing import Any

import pytest

from memory_of_you.telegram_export import load_export
from tests.memory_of_you.telegram_export import fixtures

# Every entity type the exporter writes, in its order, each with the extra key
# it may carry, the text it stands on and what it contributes. A text link is
# the only one that brings more than its own text.
DOCUMENTED_ENTITIES = [
    ("unknown", {}, "a part of no known type", "a part of no known type"),
    ("mention", {}, "@someone", "@someone"),
    ("hashtag", {}, "#topic", "#topic"),
    ("bot_command", {}, "/start", "/start"),
    ("link", {}, "https://example.org", "https://example.org"),
    ("email", {}, "someone@example.org", "someone@example.org"),
    ("bold", {}, "a bold part", "a bold part"),
    ("italic", {}, "an italic part", "an italic part"),
    ("code", {}, "a code part", "a code part"),
    ("pre", {"language": "python"}, "a pre part", "a pre part"),
    ("plain", {}, "a plain part", "a plain part"),
    (
        "text_link",
        {"href": "https://example.org"},
        "the docs",
        "the docs (https://example.org)",
    ),
    ("mention_name", {"user_id": "6013"}, "a display name", "a display name"),
    ("phone", {}, "+1 555 0100", "+1 555 0100"),
    ("cashtag", {}, "$TG", "$TG"),
    ("underline", {}, "an underlined part", "an underlined part"),
    ("strikethrough", {}, "a struck part", "a struck part"),
    ("blockquote", {"collapsed": "false"}, "a quoted part", "a quoted part"),
    ("bank_card", {}, "0000 0000 0000 0000", "0000 0000 0000 0000"),
    ("ton_address", {}, "EQ" + "x" * 46, "EQ" + "x" * 46),
    ("spoiler", {}, "a hidden part", "a hidden part"),
    ("custom_emoji", {"document_id": "6013"}, "a custom emoji", "a custom emoji"),
]


def message_entry(**fields: Any) -> dict[str, Any]:
    """One message entry carrying `fields`."""
    return fixtures.message(1, "1609495200", **fields)


def text_of(tmp_path: Path, message_entry: dict[str, Any]) -> str:
    """The text of the one entry of an export that holds nothing else."""
    fixtures.write_document(
        tmp_path,
        fixtures.whole_account_export(
            chats=[fixtures.chat(1, "A chat", "private_group", [message_entry])]
        ),
    )
    return load_export(tmp_path).messages(1)[0].text


def test_text_as_a_string_is_kept_whatever_text_entities_says(tmp_path):
    entry = message_entry(
        text="Hello",
        text_entities=[{"type": "bold", "text": "something else"}],
    )

    assert text_of(tmp_path, entry) == "Hello"


def test_text_as_an_array_keeps_its_strings_and_renders_its_entities(tmp_path):
    entry = message_entry(text=["See ", {"type": "bold", "text": "the docs"}, " now"])

    assert text_of(tmp_path, entry) == "See the docs now"


@pytest.mark.parametrize("text", [None, "null"], ids=["absent", "null"])
def test_text_entities_is_read_when_text_is_not_there(tmp_path, text):
    entities = [
        {"type": "plain", "text": "See "},
        {
            "type": "text_link",
            "text": "the docs",
            "href": "https://example.org/docs",
        },
        {"type": "plain", "text": " now"},
    ]
    # "null" stands for a text of another type, which reads as absent.
    entry = (
        message_entry(text=None, text_entities=entities)
        if text
        else {
            **message_entry(),
            "text_entities": entities,
        }
    )

    assert text_of(tmp_path, entry) == "See the docs (https://example.org/docs) now"


def test_a_text_link_whose_text_is_its_target_is_written_once(tmp_path):
    entry = message_entry(
        text_entities=[
            {
                "type": "text_link",
                "text": "https://example.org",
                "href": "https://example.org",
            }
        ]
    )

    assert text_of(tmp_path, entry) == "https://example.org"


@pytest.mark.parametrize(
    "type_value, extra, piece, expected",
    DOCUMENTED_ENTITIES,
    ids=[type_value for type_value, _, _, _ in DOCUMENTED_ENTITIES],
)
def test_each_documented_entity_type_contributes_what_the_spec_says(
    tmp_path, type_value, extra, piece, expected
):
    entry = message_entry(text_entities=[{"type": type_value, "text": piece, **extra}])

    assert text_of(tmp_path, entry) == expected


def test_an_entity_of_an_invented_type_contributes_its_text(tmp_path):
    entry = message_entry(text_entities=[{"type": "sparkle", "text": "a sparkle"}])

    assert text_of(tmp_path, entry) == "a sparkle"


def test_a_part_that_is_neither_a_string_nor_an_entity_contributes_nothing(tmp_path):
    entry = message_entry(text=["a ", 5, None, ["nested"], {"type": "bold"}])

    assert text_of(tmp_path, entry) == "a "


def test_a_message_carrying_only_rich_message_gets_its_placeholder_and_is_counted(
    tmp_path,
):
    # The block schema inside a rich message is unverified, so nothing of it is read.
    entry = {
        "id": 1,
        "type": "message",
        "date_unixtime": "1609495200",
        "rich_message": {"blocks": []},
    }
    assert text_of(tmp_path, entry) == "[rich message]"

    assert load_export(tmp_path).message_count() == 1
