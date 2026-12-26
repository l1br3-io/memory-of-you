"""The request and response models: camelCase on the wire, snake_case in Python."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel

from memory_of_you.ask import Answer, RefusalReason
from memory_of_you.graph import GraphHealth
from memory_of_you.ollama import OllamaStatus


class Wire(BaseModel):
    """A model whose fields are camelCase on the wire and snake_case in Python."""

    model_config = ConfigDict(
        alias_generator=to_camel, validate_by_name=True, serialize_by_alias=True
    )


class AnswerRequest(BaseModel):
    """A question as it arrives. It is trimmed and checked here, before the engine is called."""

    question: str = Field(min_length=1, max_length=500)

    @field_validator("question", mode="before")
    @classmethod
    def trimmed(cls, question: object) -> object:
        """Trim first, so that the length measured is the question's and not the blank around it."""
        return question.strip() if isinstance(question, str) else question


class TokenRequest(BaseModel):
    """A ticket as it arrives to be traded: as it was issued, checked here for its length alone."""

    ticket: str = Field(min_length=1, max_length=256)


class ErrorBody(Wire):
    """The `error` object of the envelope: a stable code and a message that names nothing."""

    code: str
    message: str


class ErrorEnvelope(Wire):
    """The one shape of every failure."""

    error: ErrorBody


class TicketIssued(Wire):
    """A ticket to trade once for the caller token."""

    ticket: str


class TokenGranted(Wire):
    """The caller token, for a ticket traded once; the one answer allowed to hold it."""

    token: str


class Citation(Wire):
    """One message an answer rests on, as the page shows it."""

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
    """A question refused, with the reason: nothing of the model's is shown."""

    status: Literal["REFUSED"] = "REFUSED"
    refusal: RefusalBody


def answered(result: Answer) -> Answered:
    """The wire form of an answer: its text, and each message it rests on under its wire names."""
    return Answered(
        answer=AnswerBody(
            text=result.text,
            citations=[
                Citation(
                    chat_id=shown.chat_id,
                    chat_name=shown.chat_name,
                    message_id=shown.message_id,
                    sent_at=shown.at,
                    sender=shown.sender,
                    excerpt=shown.excerpt,
                )
                for shown in result.citations
            ],
        )
    )


def refused(result: Answer) -> Refused:
    """The wire form of a refusal: its reason and its text."""
    return Refused(refusal=RefusalBody(reason=result.reason, text=result.text))


class OllamaHealth(Wire):
    state: Literal["REACHABLE", "UNREACHABLE", "MISSING_MODELS"]
    missing_models: list[str]


class GraphState(Wire):
    state: Literal["READY", "UNAVAILABLE"]
    storage_form: str | None  # None when the graph did not open


class HealthResponse(Wire):
    status: Literal["OK", "DEGRADED"]
    version: str
    ollama: OllamaHealth
    graph: GraphState


def ollama_health(status: OllamaStatus) -> OllamaHealth:
    """The wire form of an Ollama status: UNREACHABLE, or MISSING_MODELS when it answers without a model a question needs."""
    missing = list(status.missing_models)
    if not status.is_reachable:
        return OllamaHealth(state="UNREACHABLE", missing_models=missing)
    if missing:
        return OllamaHealth(state="MISSING_MODELS", missing_models=missing)
    return OllamaHealth(state="REACHABLE", missing_models=[])


def graph_state(report: GraphHealth | None) -> GraphState:
    """The wire form of a graph's health report; no report, for a graph that did not open, is UNAVAILABLE with no form."""
    if report is None:
        return GraphState(state="UNAVAILABLE", storage_form=None)
    return GraphState(
        state="READY" if report.is_open else "UNAVAILABLE",
        storage_form=report.storage_form,
    )
