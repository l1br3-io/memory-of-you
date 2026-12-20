"""The episode: what a citation resolves against. Its body is rendered and parsed here."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from memory_of_you.telegram_export.model import Message

HEADER_PREFIX = "# Telegram chat "
UNNAMED = "(unnamed)"
OWN_LABEL = "me"
TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
MALFORMED_BODY = "Malformed episode body"

_LINE_START = re.compile(
    r"\[c=(-?[0-9]+) m=(-?[0-9]+) t=([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z) from="
)


@dataclass(frozen=True, slots=True)
class EpisodeHeader:
    chat_id: int
    chat_name: str | None
    kind: str


@dataclass(frozen=True, slots=True)
class CitedLine:
    chat_id: int
    message_id: int
    at: datetime  # timezone-aware UTC
    sender: str  # the label, unescaped
    text: str


@dataclass(frozen=True, slots=True)
class ParsedEpisode:
    header: EpisodeHeader
    lines: tuple[CitedLine, ...]


def render_body(header: EpisodeHeader, messages: Sequence[Message]) -> str:
    """One header line, then one line per message, in the form `parse_body` reads back."""
    return "\n".join([_header(header), *(_line(message) for message in messages)])


def parse_body(body: str) -> ParsedEpisode:
    """What `render_body` wrote, exactly; a body of any other shape raises `ValueError`."""
    header_line, *message_lines = body.split("\n")
    if not message_lines:
        raise ValueError(MALFORMED_BODY)
    return ParsedEpisode(
        _parsed_header(header_line), tuple(map(_parsed_line, message_lines))
    )


def _header(header: EpisodeHeader) -> str:
    name = UNNAMED if header.chat_name is None else header.chat_name
    return f"{HEADER_PREFIX}{header.chat_id}: {name} ({header.kind})"


def _line(message: Message) -> str:
    stamp = message.at.astimezone(UTC).strftime(TIME_FORMAT)
    text = message.text.replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
    return f"[c={message.chat_id} m={message.id} t={stamp} from={_escape(_label(message))}] {text}"


def _label(message: Message) -> str:
    """`me` for the owner's own message, else the display name, else the raw sender id."""
    if message.is_mine:
        return OWN_LABEL
    if message.sender is not None:
        return message.sender
    return message.sender_id or ""


def _escape(label: str) -> str:
    return label.replace("\\", "\\\\").replace("]", "\\]")


def _parsed_header(line: str) -> EpisodeHeader:
    if not line.startswith(HEADER_PREFIX) or not line.endswith(")"):
        raise ValueError(MALFORMED_BODY)
    rest = line[len(HEADER_PREFIX) : -1]
    # The kind is the last word in brackets, so a name may hold brackets of its own.
    kind_at = rest.rfind("(")
    if kind_at in (-1, len(rest) - 1):
        raise ValueError(MALFORMED_BODY)
    id_and_name = rest[:kind_at].split(": ", 1)
    if len(id_and_name) != 2 or not id_and_name[1].endswith(" "):
        raise ValueError(MALFORMED_BODY)
    try:
        chat_id = int(id_and_name[0])
    except ValueError:
        raise ValueError(MALFORMED_BODY) from None
    name = id_and_name[1][:-1]
    return EpisodeHeader(
        chat_id, None if name == UNNAMED else name, rest[kind_at + 1 :]
    )


def _parsed_line(line: str) -> CitedLine:
    match = _LINE_START.match(line)
    if match is None:
        raise ValueError(MALFORMED_BODY)
    sender, end = _parsed_label(line, match.end())
    if end < len(line) and line[end] != " ":
        raise ValueError(MALFORMED_BODY)
    return CitedLine(
        int(match[1]), int(match[2]), _parsed_stamp(match[3]), sender, line[end + 1 :]
    )


def _parsed_stamp(stamp: str) -> datetime:
    try:
        return datetime.strptime(stamp, TIME_FORMAT).replace(tzinfo=UTC)
    except ValueError:
        raise ValueError(MALFORMED_BODY) from None


def _parsed_label(line: str, start: int) -> tuple[str, int]:
    """The label that begins at `start`, unescaped, and where it ends: just past its bracket."""
    chars: list[str] = []
    index = start
    while index < len(line):
        char = line[index]
        if char == "\\":
            if line[index + 1 : index + 2] not in ("\\", "]"):
                raise ValueError(MALFORMED_BODY)
            chars.append(line[index + 1])
            index += 2
        elif char == "]":
            return "".join(chars), index + 1
        else:
            chars.append(char)
            index += 1
    raise ValueError(MALFORMED_BODY)
