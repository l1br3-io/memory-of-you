"""The one entry point of the module: an export folder in, an `Export` out."""

import json
from datetime import UTC, datetime
from pathlib import Path

from memory_of_you.telegram_export.model import (
    Chat,
    ChatKind,
    Export,
    ExportError,
    Media,
    Message,
    MessageKind,
)
from memory_of_you.telegram_export.text import message_text, service_line, string_of

RESULT_FILE = "result.json"
UNSUPPORTED_TEXT = "[unsupported message type]"
# What an entry without a time is sorted as, so it comes after every timed entry of its chat.
NO_TIME = datetime.min.replace(tzinfo=UTC)


def load_export(export_dir: Path) -> Export:
    """Load a whole-account export; a file that is missing, unreadable, not valid JSON or shaped unlike the documented export raises `ExportError`."""
    document = _read_document(export_dir / RESULT_FILE)
    if not isinstance(document, dict):
        raise _unsupported_layout()
    entries = _chat_list(document, "chats")
    if "left_chats" in document:
        entries = entries + _chat_list(document, "left_chats")
    owner_id = _owner_id(document)
    chats: list[Chat] = []
    messages: dict[int, tuple[Message, ...]] = {}
    for number, raw_chat in enumerate(entries, start=1):
        where = f"chat {number}"
        chat_entry = _object(raw_chat, where)
        chat_id = _integer(chat_entry, "id", where)
        if chat_id in messages:
            first = list(messages).index(chat_id) + 1
            raise _mismatch(f"chats {first} and {number} share an id")
        messages[chat_id] = tuple(
            sorted(
                (
                    _message(
                        raw_message, chat_id, f"message {index} of {where}", owner_id
                    )
                    for index, raw_message in enumerate(
                        _list(chat_entry, "messages", where), start=1
                    )
                ),
                key=_order,
            )
        )
        chats.append(
            Chat(
                id=chat_id,
                name=string_of(chat_entry, "name"),
                kind=_chat_kind(chat_entry.get("type")),
            )
        )
    return Export(owner_id=owner_id, chats=chats, _messages=messages)


def _read_document(path: Path) -> object:
    """The parsed `result.json`; a file that cannot deliver one raises its own code."""
    failure = None
    try:
        content = path.read_bytes()
    except (FileNotFoundError, NotADirectoryError):
        failure = ExportError(
            "EXPORT_NOT_FOUND",
            "The export folder holds no result.json",
            "Point at the folder Telegram Desktop wrote",
        )
    except OSError:
        failure = ExportError(
            "EXPORT_UNREADABLE", "result.json cannot be read", "Check permissions"
        )
    if failure is None:
        try:
            return json.loads(content)
        except (ValueError, RecursionError):
            failure = ExportError(
                "EXPORT_INVALID_JSON",
                "result.json is not complete, valid JSON",
                "Re-run the export and let it finish",
            )
    # Raised outside the except blocks, so the parser's exception is not chained
    # to ours: a JSONDecodeError keeps the whole document in its `doc`.
    raise failure


def _chat_list(document: dict[str, object], key: str) -> list[object]:
    """The `list` inside one `{about, list}` block; a block that is absent or of any other shape is no layout we read."""
    block = document.get(key)
    if not isinstance(block, dict) or not isinstance(block.get("list"), list):
        raise _unsupported_layout()
    return block["list"]


def _unsupported_layout() -> ExportError:
    """The error for a file that is not a whole-account export."""
    return ExportError(
        "EXPORT_UNSUPPORTED_LAYOUT",
        "The export is not a whole-account export",
        'Export the whole account with "Machine-readable JSON"',
    )


def _mismatch(what: str) -> ExportError:
    """The error for a shape this version does not read; it says where by position and never what was there."""
    return ExportError(
        "EXPORT_SCHEMA_MISMATCH",
        f"The export is shaped unlike the documented one: {what}",
        "Report the counts; the export may come from an unsupported version",
    )


def _message(
    raw_message: object, chat_id: int, where: str, owner_id: int | None
) -> Message:
    """One entry as a `Message`; only `id` and `type` have to be there, a message or a service entry needs a time too, and every other key is read by kind."""
    raw = _object(raw_message, where)
    message_id = _integer(raw, "id", where)
    kind = _kind(raw, where)
    at = _moment(raw.get("date_unixtime"))
    # The exporter writes an unsupported entry as an id and a type alone, so it names no time.
    if at is None and kind is not MessageKind.UNSUPPORTED:
        raise _mismatch(f"{where} has no date_unixtime")
    sender = sender_id = None
    if kind is MessageKind.MESSAGE:
        sender, sender_id = string_of(raw, "from"), string_of(raw, "from_id")
    elif kind is MessageKind.SERVICE:
        sender, sender_id = string_of(raw, "actor"), string_of(raw, "actor_id")
    return Message(
        chat_id=chat_id,
        id=message_id,
        at=at,
        kind=kind,
        sender_id=sender_id,
        sender=sender,
        is_mine=_own_message(sender_id, owner_id),
        text=_text(raw, kind),
        reply_to=_integer_or_none(raw, "reply_to_message_id"),
        edited_at=_moment(raw.get("edited_unixtime")),
        forwarded_from=string_of(raw, "forwarded_from"),
        media_type=string_of(raw, "media_type"),
        media=_media(raw),
    )


def _media(raw: dict[str, object]) -> Media | None:
    """What a media key says, carried and never opened (SPEC-telegram-media.md, Task 2): the file's facts under `file`, the photo's under `photo`, and `None` when neither key is there. A sentence the exporter wrote in a key's place is kept as written, and a width and a height are read only together."""
    if "file" in raw:
        width, height = _both_dimensions(raw)
        return Media(
            key="file",
            path=string_of(raw, "file") or "",
            name=string_of(raw, "file_name"),
            mime_type=string_of(raw, "mime_type"),
            size=_integer_or_none(raw, "file_size"),
            duration=_integer_or_none(raw, "duration_seconds"),
            width=width,
            height=height,
        )
    if "photo" in raw:
        width, height = _both_dimensions(raw)
        return Media(
            key="photo",
            path=string_of(raw, "photo") or "",
            name=None,
            mime_type=None,
            size=_integer_or_none(raw, "photo_file_size"),
            duration=None,
            width=width,
            height=height,
        )
    return None


def _both_dimensions(raw: dict[str, object]) -> tuple[int | None, int | None]:
    """The width and the height when the export wrote both; anything short of both leaves both out, as the exporter writes them together or not at all."""
    width = _integer_or_none(raw, "width")
    height = _integer_or_none(raw, "height")
    return (width, height) if width is not None and height is not None else (None, None)


def _text(raw: dict[str, object], kind: MessageKind) -> str:
    """What an entry says by its kind: an unsupported one is a placeholder, a service one a description, and a message its media in front of its text."""
    if kind is MessageKind.UNSUPPORTED:
        return UNSUPPORTED_TEXT
    if kind is MessageKind.SERVICE:
        return service_line(raw)
    return message_text(raw)


def _order(message: Message) -> tuple[bool, datetime, int]:
    """What a chat's messages are sorted by: time first, then id, and an entry without a time last."""
    timed = message.at is not None
    return (not timed, message.at if timed else NO_TIME, message.id)


def _kind(raw: dict[str, object], where: str) -> MessageKind:
    """The kind of one entry from its `type`; a type outside the three is `UNSUPPORTED`, and no type at all is no shape we read."""
    type_value = raw.get("type")
    if not isinstance(type_value, str):
        raise _mismatch(f"{where} has no type")
    try:
        return MessageKind(type_value)
    except ValueError:
        return MessageKind.UNSUPPORTED


def _object(value: object, where: str) -> dict[str, object]:
    """`value` as a JSON object; anything else is no shape we read."""
    if not isinstance(value, dict):
        raise _mismatch(f"{where} is not an object")
    return value


def _list(holder: dict[str, object], key: str, where: str) -> list[object]:
    """The list `holder[key]` has to hold; one that is absent or of another type is no shape we read."""
    value = holder.get(key)
    if isinstance(value, list):
        return value
    raise _mismatch(f"{where} has no {key} list")


def _integer(holder: dict[str, object], key: str, where: str) -> int:
    """The integer `holder[key]` has to hold; one that is absent or of another type is no shape we read."""
    value = _integer_or_none(holder, key)
    if value is None:
        raise _mismatch(f"{where} has no integer {key}")
    return value


def _integer_or_none(holder: dict[str, object], key: str) -> int | None:
    """An integer the holder may carry; absent or of another type reads as absent."""
    value = holder.get(key)
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def _moment(value: object) -> datetime | None:
    """The timezone-aware UTC time of a `*_unixtime` string; anything that names no time is `None`."""
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromtimestamp(int(value), UTC)
    except (OSError, OverflowError, ValueError):
        return None


def _own_message(sender_id: str | None, owner_id: int | None) -> bool | None:
    """Whether the sender is the owner, which only their ids can tell; with either id missing it is `None`."""
    if owner_id is None or sender_id is None:
        return None
    return sender_id == f"user{owner_id}"


def _owner_id(document: dict[str, object]) -> int | None:
    """The owner's user id; `None` when the export carries none that is a number."""
    personal = document.get("personal_information")
    if not isinstance(personal, dict):
        return None
    return _integer_or_none(personal, "user_id")


def _chat_kind(value: object) -> ChatKind:
    """The kind of one chat; a type that is null or not one of the ten is `UNKNOWN`."""
    try:
        return ChatKind(value)
    except ValueError:
        return ChatKind.UNKNOWN
