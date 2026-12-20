"""The data this module hands out: the only types that cross its boundary."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class ChatKind(StrEnum):
    """The chat types Telegram Desktop writes, and `UNKNOWN` for any other."""

    SAVED_MESSAGES = "saved_messages"
    REPLIES = "replies"
    VERIFICATION_CODES = "verification_codes"
    PERSONAL_CHAT = "personal_chat"
    BOT_CHAT = "bot_chat"
    PRIVATE_GROUP = "private_group"
    PRIVATE_SUPERGROUP = "private_supergroup"
    PUBLIC_SUPERGROUP = "public_supergroup"
    PRIVATE_CHANNEL = "private_channel"
    PUBLIC_CHANNEL = "public_channel"
    UNKNOWN = "unknown"


class MessageKind(StrEnum):
    """The three types a message entry can have."""

    MESSAGE = "message"
    SERVICE = "service"
    UNSUPPORTED = "unsupported"


@dataclass(frozen=True, slots=True)
class Chat:
    id: int  # bare peer id from the export
    name: str | None  # null or absent in the export becomes None
    kind: ChatKind  # any other or null type becomes UNKNOWN


@dataclass(frozen=True, slots=True)
class Message:
    chat_id: int
    id: int  # Telegram message id; may be negative
    at: datetime  # timezone-aware UTC, always from date_unixtime
    kind: MessageKind
    sender_id: str | None  # raw prefixed id such as "user123" or "channel456"
    sender: str | None  # display name: "from", or "actor" for service messages
    is_mine: bool | None  # None when the export carries no owner id
    text: str  # rendered text, service description, or a placeholder
    reply_to: int | None
    edited_at: datetime | None
    forwarded_from: str | None
    media_type: str | None


class ExportError(Exception):
    """An error the owner can act on: a stable code, a safe message, a hint."""

    def __init__(self, code: str, message: str, hint: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint


@dataclass(frozen=True, slots=True)
class Export:
    owner_id: int | None
    chats: list[Chat]
