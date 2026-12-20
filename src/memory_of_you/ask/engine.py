"""The answer engine: retrieve, ask, check the reply in code, retry once, or refuse."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from memory_of_you.ask.settings import AskSettings
from memory_of_you.graph import Graph


class RefusalReason(StrEnum):
    """Why no answer is shown."""

    NOTHING_RETRIEVED = "NOTHING_RETRIEVED"
    NOT_IN_HISTORY = "NOT_IN_HISTORY"
    INVALID_MODEL_OUTPUT = "INVALID_MODEL_OUTPUT"


# Written in this module, never by the model: one fixed text for each reason.
REFUSAL_TEXT = {
    RefusalReason.NOTHING_RETRIEVED: "Nothing in your history matches this question.",
    RefusalReason.NOT_IN_HISTORY: "Your history does not contain an answer to this.",
    RefusalReason.INVALID_MODEL_OUTPUT: (
        "No reply from the model could be checked against your messages, "
        "so no answer is shown."
    ),
}


@dataclass(frozen=True, slots=True)
class Citation:
    chat_id: int
    chat_name: str | None
    message_id: int
    at: datetime | None  # timezone-aware UTC; None for a message without a time
    sender: str  # "me" for the owner's own messages
    excerpt: str  # the message text, cut at 200 characters


@dataclass(frozen=True, slots=True)
class Answer:
    is_refused: bool
    text: str
    citations: tuple[Citation, ...]  # empty when refused
    reason: RefusalReason | None  # set when refused


async def answer(question: str, graph: Graph, settings: AskSettings) -> Answer:
    """Answer `question` from the messages found for it, or refuse: a citation only ever names a message the model was shown."""
    asked = _checked_question(question, settings.question_max_chars)
    found = await graph.search(asked)
    if found.episode_ids:
        raise NotImplementedError
    return _refusal(RefusalReason.NOTHING_RETRIEVED)


def _checked_question(question: str, max_chars: int) -> str:
    """`question` trimmed; blank or longer than `max_chars` raises `ValueError`."""
    asked = question.strip()
    if not 1 <= len(asked) <= max_chars:
        raise ValueError(
            f"The question must be 1 to {max_chars} characters after trimming"
        )
    return asked


def _refusal(reason: RefusalReason) -> Answer:
    """The refused answer for `reason`: its fixed text, and no citation."""
    return Answer(True, REFUSAL_TEXT[reason], (), reason)
