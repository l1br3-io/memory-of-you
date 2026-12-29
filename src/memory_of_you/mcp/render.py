"""The text of a result: an answer with the messages it rests on, or a refusal's sentence, as the one string the model reads."""

from datetime import UTC, datetime

from memory_of_you.mcp import wire
from memory_of_you.mcp.engine_client import Answered, Refused

SOURCES_HEADING = "Sources:"
# The id of the source whose lines print as they always have. `mcp` loads nothing
# of `ingest` to read an answer, so the id is written here and not imported.
TELEGRAM = "telegram"


def answer_text(result: Answered) -> str:
    """An answer as the model reads it: its text, a blank line, and `Sources:` with one numbered line per citation; the text alone when there are none."""
    if not result.citations:
        return result.text
    lines = [result.text, "", SOURCES_HEADING]
    lines.extend(
        _line_of(number, shown) for number, shown in enumerate(result.citations, 1)
    )
    return "\n".join(lines)


def refusal_text(result: Refused) -> str:
    """A refusal as the engine wrote it, alone."""
    return result.text


def _line_of(number: int, shown: wire.Citation) -> str:
    """`<n>. [<source>: ]<chat>: <sender>, <time>: <excerpt>`: a source other than Telegram names itself first, and a chat's name or a time the server did not send is left out."""
    named = f"{shown.chat_name}: " if shown.chat_name else ""
    at = f", {_in_utc(shown.sent_at)}" if shown.sent_at is not None else ""
    return f"{number}. {_label_of(shown)}{named}{shown.sender}{at}: {shown.excerpt}"


def _label_of(shown: wire.Citation) -> str:
    """The source's label and a colon on a line of any source but Telegram, when the server sent one; nothing on Telegram's line."""
    if shown.source == TELEGRAM or not shown.source_label:
        return ""
    return f"{shown.source_label}: "


def _in_utc(moment: datetime) -> str:
    """The minute in UTC, as `YYYY-MM-DD HH:MM`; a time without a zone is read as UTC."""
    if moment.tzinfo is not None:
        moment = moment.astimezone(UTC)
    return (
        f"{moment.year:04d}-{moment.month:02d}-{moment.day:02d} "
        f"{moment.hour:02d}:{moment.minute:02d}"
    )
