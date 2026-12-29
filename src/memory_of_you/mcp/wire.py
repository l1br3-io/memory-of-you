"""The server's JSON as `moy-mcp` reads it: an answer, a refusal and the error envelope. This module imports no other module of this project, so the graph stack is never loaded to read an answer."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
from pydantic.alias_generators import to_camel

QUESTION_MAX_CHARS = 500  # the API's bound on a question, trimmed
MAX_CODE_CHARS = 32  # of an error code from the server
MAX_MESSAGE_CHARS = 200  # of an error message from the server
CODE_PATTERN = (
    r"^[A-Z0-9_]+$"  # the API's codes: upper-case words joined by underscores
)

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
    source: str  # the id of the source the message came from
    source_label: str  # what a person reads for it, as the server sends it


class AnswerBody(Wire):
    text: str
    citations: list[Citation]


class ModelInfo(Wire):
    """Which model answered: the one on this machine, or the cloud model the owner ticked for this question. `moy-mcp` never ticks, and reads it for what it is."""

    kind: Literal["local", "cloud"]
    name: str


class Answered(Wire):
    """A question answered: which model answered, the answer and the messages it rests on."""

    status: Literal["ANSWERED"] = "ANSWERED"
    model: ModelInfo
    answer: AnswerBody


class RefusalBody(Wire):
    reason: RefusalReason
    text: str


class Refused(Wire):
    """A question refused, with the reason: a sentence the engine wrote, never the model."""

    status: Literal["REFUSED"] = "REFUSED"
    refusal: RefusalBody


class ErrorBody(Wire):
    """The `error` object of the envelope: a stable code and a message that names nothing, each within its bound."""

    code: str = Field(max_length=MAX_CODE_CHARS, pattern=CODE_PATTERN)
    message: str = Field(max_length=MAX_MESSAGE_CHARS)


class ErrorEnvelope(Wire):
    """The one shape of every failure of the server."""

    error: ErrorBody


type Held = Answered | Refused | ErrorEnvelope  # what a body of the server can be

AnAnswer = Annotated[Answered | Refused, Field(discriminator="status")]
_ANSWER = TypeAdapter(AnAnswer)


def question_in_range(question: str) -> bool:
    """Whether a question is within the API's bound: 1 to `QUESTION_MAX_CHARS` characters, once trimmed."""
    return 1 <= len(question.strip()) <= QUESTION_MAX_CHARS


def parse_body(held: object) -> Held:
    """The one shape a body of the server has, read strictly; `pydantic.ValidationError` when it is none of the three."""
    if isinstance(held, dict) and "error" in held:
        return ErrorEnvelope.model_validate(held)
    return _ANSWER.validate_python(held)
