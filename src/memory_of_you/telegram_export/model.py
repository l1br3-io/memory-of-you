"""The data this module hands out: the only types that cross its boundary."""

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Protocol, runtime_checkable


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


@runtime_checkable
class Conversation(Protocol):
    """What the pipeline reads of a conversation, of any source. Its kind is a `ChatKind` or a plain word, and is always read with `str()`."""

    id: int
    name: str | None
    kind: ChatKind | str


@dataclass(frozen=True, slots=True)
class Media:
    """What a message's media key said, carried and never opened: the parser reads the key's facts alone (SPEC-telegram-media.md, Task 2).

    `path` is a relative path, or the exporter's sentence for a file the
    export does not hold; `included` tells the two apart. Every other fact
    is what the export wrote, absent key and all.
    """

    key: str  # "file" or "photo": the key the export wrote it under
    path: str  # what the key said: a relative path, or the exporter's sentence
    name: str | None  # a document's file_name, as the export wrote it
    mime_type: str | None
    size: int | None  # file_size, or photo_file_size for a photo
    duration: int | None  # seconds, from duration_seconds
    width: int | None
    height: int | None

    @property
    def included(self) -> bool:
        """False when the export wrote a sentence, not a path: a sentence begins with `(` and a path with a folder the exporter names."""
        return not self.path.startswith("(")


@dataclass(frozen=True, slots=True)
class Chat:
    id: int  # bare peer id from the export
    name: str | None  # null or absent in the export becomes None
    kind: ChatKind  # any other or null type becomes UNKNOWN


@dataclass(frozen=True, slots=True)
class DocumentConversation:
    """A document of an export as a conversation (SPEC-telegram-media.md, Task 9): the three fields `Conversation` reads and the `form` `plan_chat` takes before its source's, which a `Chat`, frozen with three fields, cannot carry."""

    id: int
    name: str | None
    kind: str = "document"
    form: str = "document"


@dataclass(frozen=True, slots=True)
class Message:
    chat_id: int
    id: int  # Telegram message id; may be negative
    at: datetime | None  # timezone-aware UTC from date_unixtime, or None without one
    kind: MessageKind
    sender_id: str | None  # raw prefixed id such as "user123" or "channel456"
    sender: str | None  # display name: "from", or "actor" for service messages
    is_mine: bool | None  # None with no owner id in the export, or no sender id here
    text: str  # rendered text, service description, or a placeholder
    reply_to: int | None
    edited_at: datetime | None
    forwarded_from: str | None
    media_type: str | None
    media: Media | None = None  # what a media key said; None without one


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
    chats: list[Chat]  # "chats.list" then "left_chats.list", in file order
    # Each chat's messages as `messages` hands them out, by chat id. Kept out of
    # the repr, which would otherwise hold every message of the export.
    _messages: dict[int, tuple[Message, ...]] = field(repr=False)

    @classmethod
    def of(
        cls,
        owner_id: int | None,
        chats: Sequence[Conversation],
        messages: Mapping[int, Sequence[Message]],
    ) -> "Export":
        """An export a reader builds: the public way in, since the constructor's messages come under a private name. Neither this nor `Conversation` joins the package's `__all__`, which a test pins."""
        return cls(
            owner_id=owner_id,
            chats=list(chats),
            _messages={chat_id: tuple(items) for chat_id, items in messages.items()},
        )

    def messages(self, chat_id: int) -> Sequence[Message]:
        """The messages of one chat in ascending `(at, id)` order, an entry without a time last; a chat the export does not hold has none."""
        return self._messages.get(chat_id, ())

    def message_count(self) -> int:
        """How many message entries the export holds, left chats and repeated ids included."""
        return sum(len(messages) for messages in self._messages.values())

    def duplicate_id_counts(self) -> dict[int, int]:
        """For each chat that repeats a message id, how many entries repeat one an earlier entry already has."""
        counts: dict[int, int] = {}
        for chat_id, messages in self._messages.items():
            appearances = Counter(message.id for message in messages)
            repeated = sum(number - 1 for number in appearances.values())
            if repeated:
                counts[chat_id] = repeated
        return counts
