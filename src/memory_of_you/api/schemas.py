"""The request and response models: camelCase on the wire, snake_case in Python."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from memory_of_you.graph import GraphHealth
from memory_of_you.ollama import OllamaStatus


class Wire(BaseModel):
    """A model whose fields are camelCase on the wire and snake_case in Python."""

    model_config = ConfigDict(
        alias_generator=to_camel, validate_by_name=True, serialize_by_alias=True
    )


class AnswerRequest(BaseModel):
    """A question as it arrives. It is checked here, before the engine is called."""

    question: str = Field(min_length=1, max_length=500)


class ErrorBody(Wire):
    """The `error` object of the envelope: a stable code and a message that names nothing."""

    code: str
    message: str


class ErrorEnvelope(Wire):
    """The one shape of every failure."""

    error: ErrorBody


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
