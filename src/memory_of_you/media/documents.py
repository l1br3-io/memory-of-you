"""A document to a conversation (SPEC-telegram-media.md, Behaviour 4; decision 5): its text, cut as a folder's files are cut, as one conversation of the Telegram source."""

from typing import TYPE_CHECKING

from memory_of_you.files import file_id
from memory_of_you.files.text_file import split
from memory_of_you.media.text import tidy
from memory_of_you.telegram_export.model import (
    DocumentConversation,
    Message,
    MessageKind,
)

if TYPE_CHECKING:
    from memory_of_you.files.text_file import FileText
    from memory_of_you.ingest.settings import IngestSettings

# A document's name on the header and on its message's line, one line and
# no longer than this (Behaviour 4).
NAME_MAX_CHARS = 120


def conversation(
    message: Message,
    file_text: "FileText",
    settings: "IngestSettings",
) -> tuple[DocumentConversation, list[Message]]:
    """The conversation a document becomes, and its messages: the id by `local-files`' rule over the path as the export wrote it, the file's name tidied to one line and 120 characters or none, and each piece of the text a message with the sender's time and label."""
    media = message.media
    chat = DocumentConversation(
        id=file_id(media.path),
        name=None if media.name is None else tidy(media.name, NAME_MAX_CHARS),
    )
    messages = [
        Message(
            chat_id=chat.id,
            id=number,
            at=message.at,
            kind=MessageKind.MESSAGE,
            sender_id=message.sender_id,
            sender=message.sender,
            is_mine=message.is_mine,
            text=piece,
            reply_to=None,
            edited_at=None,
            forwarded_from=message.forwarded_from,
            media_type=None,
        )
        for number, piece in enumerate(split(file_text.text, settings), start=1)
    ]
    return chat, messages
