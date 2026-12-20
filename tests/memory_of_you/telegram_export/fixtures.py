"""Builders of synthetic Telegram exports, shaped by the source facts in SPEC-telegram-export.md and nothing else.

Every builder returns plain data. `write_document` stores it as the export's
`result.json`; `write_text` stores text that is not whole JSON. A real export
is never read.
"""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

RESULT_FILE = "result.json"
# The exporter writes a sentence of its own here. Nothing reads it, so it is not copied.
ABOUT = "synthetic export"

# Planted as a chat name, a sender name and a message text: no error and no log
# record may carry one out.
CHAT_MARKER = "MARKER-the-chat"
SENDER_MARKER = "MARKER-the-sender"
TEXT_MARKER = "MARKER-the-text"
MARKERS = (CHAT_MARKER, SENDER_MARKER, TEXT_MARKER)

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


def chat(
    chat_id: int, name: str | None, kind: str | None, messages: list[Any] | None = None
) -> dict[str, Any]:
    """One chat as the exporter writes it: `name`, `type`, `id`, `messages`, in that order."""
    return {
        "name": name,
        "type": kind,
        "id": chat_id,
        "messages": [] if messages is None else messages,
    }


def message(
    message_id: int,
    date_unixtime: str,
    sender: str | None = None,
    from_id: str | None = None,
    **fields: Any,
) -> dict[str, Any]:
    """One message entry: the four base keys, `from` and `from_id`, then whatever else it carries.

    `date` is `date_unixtime` in the exporter's format. The parser never reads it.
    """
    seconds = int(date_unixtime)
    return {
        "id": message_id,
        "type": "message",
        "date": datetime.fromtimestamp(seconds, UTC).strftime("%Y-%m-%dT%H:%M:%S"),
        "date_unixtime": date_unixtime,
        "from": sender,
        "from_id": from_id,
        **fields,
    }


def service(
    message_id: int,
    date_unixtime: str,
    actor: str | None = None,
    actor_id: str | None = None,
    **fields: Any,
) -> dict[str, Any]:
    """One service entry: the keys of a message entry, with `type: service` and `actor` in place of a sender."""
    return message(
        message_id,
        date_unixtime,
        **{"type": "service", "actor": actor, "actor_id": actor_id, **fields},
    )


def whole_account_export(
    chats: list[Any], left_chats: list[Any] | None = None, user_id: int | None = None
) -> dict[str, Any]:
    """A whole-account export: the owner's block when there is one, then `chats` and `left_chats` as `{about, list}`.

    A `left_chats` left out is a key that is absent.
    """
    document: dict[str, Any] = {}
    if user_id is not None:
        document["personal_information"] = {"user_id": user_id}
    document["chats"] = {"about": ABOUT, "list": chats}
    if left_chats is not None:
        document["left_chats"] = {"about": ABOUT, "list": left_chats}
    return document


def write_document(export_dir: Path, document: object) -> Path:
    """Store `document` as the export's `result.json` and return the file."""
    return write_text(export_dir, json.dumps(document))


def write_text(export_dir: Path, text: str) -> Path:
    """Store `text` as it stands, for a file that is not whole JSON."""
    export_dir.mkdir(parents=True, exist_ok=True)
    path = export_dir / RESULT_FILE
    path.write_text(text, encoding="utf-8")
    return path
