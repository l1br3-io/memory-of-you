"""The server's JSON as `moy-mcp` reads it: an answer, a refusal and the error envelope. This module imports no other module of this project, so the graph stack is never loaded to read an answer."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel

QUESTION_MAX_CHARS = 500  # the API's bound on a question, trimmed

RefusalReason = Literal["NOTHING_RETRIEVED", "NOT_IN_HISTORY", "INVALID_MODEL_OUTPUT"]


class Wire(BaseModel):
    """A model whose fields are camelCase on the wire and snake_case in Python, as the API serializes them."""

    model_config = ConfigDict(
        alias_generator=to_camel, validate_by_name=True, serialize_by_alias=True
    )


class Citation(Wire):
    """One message an answer rests on, as the page shows it; no id of it is passed on."""

    chat_id: int
    chat_name: str | None
    message_id: int
    sent_at: datetime | None  # None for a message without a time
    sender: str
    excerpt: str


class AnswerBody(Wire):
    text: str
    citations: list[Citation]


class Answered(Wire):
    """A question answered: the answer and the messages it rests on."""

    status: Literal["ANSWERED"] = "ANSWERED"
    answer: AnswerBody


class RefusalBody(Wire):
    reason: RefusalReason
    text: str


class Refused(Wire):
    """A question refused, with the reason: a sentence the engine wrote, never the model."""

    status: Literal["REFUSED"] = "REFUSED"
    refusal: RefusalBody


class ErrorBody(Wire):
    """The `error` object of the envelope: a stable code and a message that names nothing."""

    code: str
    message: str


class ErrorEnvelope(Wire):
    """The one shape of every failure of the server."""

    error: ErrorBody


def question_in_range(question: str) -> bool:
    """Whether a question is within the API's bound: 1 to `QUESTION_MAX_CHARS` characters, once trimmed."""
    return 1 <= len(question.strip()) <= QUESTION_MAX_CHARS
