"""The text of a result: an answer with the messages it rests on, or a refusal's sentence, as the one string the model reads."""

from datetime import UTC, datetime

from memory_of_you.mcp import wire
from memory_of_you.mcp.engine_client import Answered, Refused

SOURCES_HEADING = "Sources:"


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
    """`<n>. <chat>: <sender>, <time>: <excerpt>`, without the chat's name or the time the server did not send."""
    named = f"{shown.chat_name}: " if shown.chat_name else ""
    at = f", {_in_utc(shown.sent_at)}" if shown.sent_at is not None else ""
    return f"{number}. {named}{shown.sender}{at}: {shown.excerpt}"


def _in_utc(moment: datetime) -> str:
    """The minute in UTC, as `YYYY-MM-DD HH:MM`; a time without a zone is read as UTC."""
    if moment.tzinfo is not None:
        moment = moment.astimezone(UTC)
    return (
        f"{moment.year:04d}-{moment.month:02d}-{moment.day:02d} "
        f"{moment.hour:02d}:{moment.minute:02d}"
    )
