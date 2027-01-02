"""The request and response models: camelCase on the wire, snake_case in Python."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel

from memory_of_you.ask import Answer, RefusalReason
from memory_of_you.graph import GraphHealth
from memory_of_you.graph.cloud import CloudHealth
from memory_of_you.ingest import KNOWN, label_of
from memory_of_you.ollama import OllamaStatus
from memory_of_you.speech import SpeechHealth, SpeechState
from memory_of_you.tts.settings import TtsHealth, TtsState


class Wire(BaseModel):
    """A model whose fields are camelCase on the wire and snake_case in Python."""

    model_config = ConfigDict(
        alias_generator=to_camel, validate_by_name=True, serialize_by_alias=True
    )


class AnswerRequest(BaseModel):
    """A question as it arrives. It is trimmed and checked here, before the engine is called.

    `use_cloud` is the owner's tick on this one question: a JSON boolean, false
    when left out, and nothing else is taken for it.
    """

    question: str = Field(min_length=1, max_length=500)
    use_cloud: bool = Field(default=False, alias="useCloud", strict=True)

    @field_validator("question", mode="before")
    @classmethod
    def trimmed(cls, question: object) -> object:
        """Trim first, so that the length measured is the question's and not the blank around it."""
        return question.strip() if isinstance(question, str) else question


class TokenRequest(BaseModel):
    """A ticket as it arrives to be traded: as it was issued, checked here for its length alone."""

    ticket: str = Field(min_length=1, max_length=256)


class SpeechRequest(BaseModel):
    """A text to read aloud, as it arrives. It is trimmed and checked here, before the synthesizer is called.

    The model carries no length bound on this machine's scale: the handler
    checks the setting's own limit, being the one place that knows it.
    """

    text: str = Field(min_length=1)

    @field_validator("text", mode="before")
    @classmethod
    def trimmed(cls, text: object) -> object:
        """Trim first, so that the length measured is the text's and not the blank around it."""
        return text.strip() if isinstance(text, str) else text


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
    source: str  # the id of the source the message came from
    source_label: str  # what a person reads for it: the registry's, else the id itself


class AnswerBody(Wire):
    text: str
    citations: list[Citation]


class ModelInfo(Wire):
    """Which model answered: the one on this machine, or the cloud model the owner ticked for this question."""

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
    """A question refused, with the reason: nothing of the model's is shown."""

    status: Literal["REFUSED"] = "REFUSED"
    refusal: RefusalBody


def answered(result: Answer, model: ModelInfo) -> Answered:
    """The wire form of an answer: which model gave it, its text, and each message it rests on under its wire names."""
    return Answered(
        model=model,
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
                    source=shown.source,
                    source_label=label_of(shown.source, KNOWN),
                )
                for shown in result.citations
            ],
        ),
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


class CloudState(Wire):
    """The cloud as it is now: ready for a tick or not, and what is missing when it is not. It holds no secret: the host, never the path or the key."""

    state: Literal["OFF", "NOT_READY", "READY"]
    model: str | None  # None unless the model is set
    host: str | None  # the base URL's host
    missing: list[str]  # some of base_url, model, key, in that order


class SpeechReport(Wire):
    """Speech as health reports it: set up or not, and the language in force. No path is named."""

    state: SpeechState
    language: str | None  # None while the model detects


class TtsStateBody(Wire):
    """The reading as health reports it: set up or not. No path is named."""

    state: TtsState


class HealthResponse(Wire):
    status: Literal["OK", "DEGRADED"]
    version: str
    ollama: OllamaHealth
    graph: GraphState
    cloud: CloudState  # reported, and never part of what decides `status`
    speech: SpeechReport  # reported, and never part of what decides `status`
    tts: TtsStateBody  # reported, and never part of what decides `status`


class Transcribed(Wire):
    """A transcription: model output checked, for the field and nothing more."""

    text: str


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


def cloud_state(health: CloudHealth) -> CloudState:
    """The wire form of the cloud's state, as the completer reports it: what is missing, and no value that could be a secret."""
    return CloudState(
        state=health.state,
        model=health.model,
        host=health.host,
        missing=list(health.missing),
    )


def speech_state(health: SpeechHealth) -> SpeechReport:
    """The wire form of the speech health: the state and the language, and never a path."""
    return SpeechReport(state=health.state, language=health.language)


def tts_state(health: TtsHealth) -> TtsStateBody:
    """The wire form of the reading's health: the state, and never a path."""
    return TtsStateBody(state=health.state)
