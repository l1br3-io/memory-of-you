"""The episode: what a citation resolves against. Its body is rendered and parsed here, and a chat is planned into episodes."""

import hashlib
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from memory_of_you.ingest.settings import IngestSettings
from memory_of_you.telegram_export.model import Chat, Message

TELEGRAM_ID = "telegram"
# The title a header begins with; the prefix is the title after "# ", and a space.
TELEGRAM_TITLE = "Telegram chat"
HEADER_PREFIX = f"# {TELEGRAM_TITLE} "
UNNAMED = "(unnamed)"
OWN_LABEL = "me"
TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
MALFORMED_BODY = "Malformed episode body"

# Chosen once, on 2026-12-20: every episode's uuid hangs on it.
EPISODE_NAMESPACE = uuid.UUID("2861780e-936f-4bc1-a854-fdbd134f0786")
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

_LINE_START = re.compile(
    r"\[c=(-?[0-9]+) m=(-?[0-9]+)(?: t=([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z))? from="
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
    at: datetime | None  # timezone-aware UTC; None for a message without a time
    sender: str  # the label, unescaped
    text: str


@dataclass(frozen=True, slots=True)
class ParsedEpisode:
    header: EpisodeHeader
    lines: tuple[CitedLine, ...]


@dataclass(frozen=True, slots=True)
class EpisodePlan:
    uuid: str  # uuid5 of the name
    name: str  # telegram:<chat_id>#<start>:<first>-<last>
    chat_id: int
    start_ordinal: int  # position of the first message in the chat's sorted stream
    first_id: int
    last_id: int
    message_count: int
    body: str
    body_hash: str  # sha256 of the body
    reference_time: datetime  # timezone-aware UTC
    source_description: str  # "Telegram chat <chat_id>"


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


def plan_chat(
    chat: Chat, messages: Sequence[Message], settings: IngestSettings
) -> list[EpisodePlan]:
    """A chat's messages, in order, cut into episodes inside the limits; each message whole, in exactly one episode."""
    header = EpisodeHeader(chat.id, chat.name, chat.kind.value)
    header_line = _header(header)
    plans: list[EpisodePlan] = []
    episode: list[Message] = []
    length = len(header_line)
    planned = 0
    for message in messages:
        line = _line(message)
        if episode and _closes(episode, length, line, message, settings):
            plans.append(_plan(header, episode, planned))
            planned += len(episode)
            episode = []
            length = len(header_line)
        episode.append(message)
        length += len(line) + 1
    if episode:
        plans.append(_plan(header, episode, planned))
    return plans


def _closes(
    episode: Sequence[Message],
    length: int,
    line: str,
    message: Message,
    settings: IngestSettings,
) -> bool:
    """Whether the episode in progress ends before `message`: a limit would be exceeded, or the gap since its last message is."""
    if len(episode) >= settings.episode_max_messages:
        return True
    if length + len(line) + 1 > settings.episode_max_chars:
        return True
    previous = episode[-1]
    if previous.at is None or message.at is None:
        return False
    return message.at - previous.at > timedelta(hours=settings.episode_max_gap_hours)


def _plan(
    header: EpisodeHeader, messages: list[Message], start_ordinal: int
) -> EpisodePlan:
    body = render_body(header, messages)
    name = (
        f"telegram:{header.chat_id}#{start_ordinal}:{messages[0].id}-{messages[-1].id}"
    )
    return EpisodePlan(
        uuid=str(uuid.uuid5(EPISODE_NAMESPACE, name)),
        name=name,
        chat_id=header.chat_id,
        start_ordinal=start_ordinal,
        first_id=messages[0].id,
        last_id=messages[-1].id,
        message_count=len(messages),
        body=body,
        body_hash=hashlib.sha256(body.encode("utf-8")).hexdigest(),
        reference_time=_reference_time(messages),
        source_description=f"Telegram chat {header.chat_id}",
    )


def _reference_time(messages: Sequence[Message]) -> datetime:
    """The first timed message's time, in UTC; the Unix epoch when none has one."""
    for message in messages:
        if message.at is not None:
            return message.at.astimezone(UTC)
    return EPOCH


def _one_line(text: str) -> str:
    """`text` with every line break (`\\r\\n`, `\\n`, `\\r`) replaced by one space."""
    return text.replace("\r\n", " ").replace("\n", " ").replace("\r", " ")


def _header(header: EpisodeHeader) -> str:
    name = UNNAMED if header.chat_name is None else header.chat_name
    return f"{HEADER_PREFIX}{header.chat_id}: {_one_line(name)} ({header.kind})"


def _line(message: Message) -> str:
    time = (
        ""
        if message.at is None
        else f" t={message.at.astimezone(UTC).strftime(TIME_FORMAT)}"
    )
    return f"[c={message.chat_id} m={message.id}{time} from={_escape(_label(message))}] {_one_line(message.text)}"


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
    at = None if match[3] is None else _parsed_stamp(match[3])
    return CitedLine(int(match[1]), int(match[2]), at, sender, line[end + 1 :])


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
