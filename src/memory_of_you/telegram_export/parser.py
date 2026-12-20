"""The one entry point of the module: an export folder in, an `Export` out."""

import json
from pathlib import Path

from memory_of_you.telegram_export.model import Chat, ChatKind, Export, ExportError

RESULT_FILE = "result.json"


def load_export(export_dir: Path) -> Export:
    """Load a whole-account export; a file that is missing, unreadable, not valid JSON or of another layout raises `ExportError`."""
    document = _read_document(export_dir / RESULT_FILE)
    if not isinstance(document, dict):
        raise _unsupported_layout()
    entries = _chat_list(document, "chats")
    if "left_chats" in document:
        entries = entries + _chat_list(document, "left_chats")
    return Export(
        owner_id=_owner_id(document), chats=[_chat(entry) for entry in entries]
    )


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


def _owner_id(document: dict[str, object]) -> int | None:
    """The owner's user id; `None` when the export carries no personal information."""
    personal = document.get("personal_information")
    if not isinstance(personal, dict):
        return None
    return personal.get("user_id")


def _chat(entry: dict[str, object]) -> Chat:
    """The chat of one entry; a type that is null or not one of the ten is `UNKNOWN`."""
    try:
        kind = ChatKind(entry.get("type"))
    except ValueError:
        kind = ChatKind.UNKNOWN
    return Chat(id=entry["id"], name=entry.get("name"), kind=kind)
