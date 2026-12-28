"""Premises the cloud completer stands on, each proven on the installed libraries before anything is built on it (SPEC-cloud-llm.md, Testing strategy)."""

import ast
import asyncio
import inspect
import logging
from pathlib import Path
from types import SimpleNamespace

import httpx2
import openai
import pytest
from graphiti_core.llm_client import LLMClient, LLMConfig
from graphiti_core.llm_client.errors import EmptyResponseError, RateLimitError
from graphiti_core.llm_client.openai_generic_client import OpenAIGenericClient
from graphiti_core.prompts.models import Message

from memory_of_you.ask.settings import AskSettings
from memory_of_you.graph import cloud
from memory_of_you.graph.cloud import (
    ALLOWED_HEADERS,
    CLOUD_TIMEOUT_SECONDS,
    build_http,
)
from memory_of_you.logging_setup import setup_logging
from memory_of_you.settings import AppSettings

MARKER = "MARKER-provider-error-body-5d1a"

# The Contract's two constants, written out here so a change to either is seen.
CONTRACT_TIMEOUT_SECONDS = 100.0
CONTRACT_HEADERS = frozenset(
    {
        "accept",
        "accept-encoding",
        "connection",
        "content-length",
        "content-type",
        "host",
        "user-agent",
        "authorization",
    }
)
# The names the table of codes sorts by: the SDK's exception classes, read
# off `openai`, and Graphiti's own two from the module that defines them.
SDK_EXCEPTIONS = (
    "APIStatusError",
    "APIConnectionError",
    "APITimeoutError",
    "AuthenticationError",
    "PermissionDeniedError",
    "RateLimitError",
)
GRAPHITI_EXCEPTIONS = (RateLimitError, EmptyResponseError)
# An address no request is ever sent to: the transport answers, nothing else.
BASE_URL = "https://cloud.example/v1"
URL = f"{BASE_URL}/chat/completions"


class RecordingHandler(logging.Handler):
    """Collects the records that reach it, so a test can assert on what arrived."""

    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


class Transport:
    """An `httpx2.MockTransport` that keeps the request it was handed."""

    def __init__(self) -> None:
        self.requests: list[httpx2.Request] = []
        self.transport = httpx2.MockTransport(self._answer)

    def _answer(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return httpx2.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    async def post(self, http, headers: dict[str, str] | None = None) -> None:
        await http.post(URL, json={"a": 1}, headers=headers)
        await http.aclose()


def imported_names(path: Path) -> set[str]:
    """Every module a file imports, by either import form, a relative one as it is written."""
    names = set()
    for node in ast.walk(
        ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    ):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.add("." * node.level + (node.module or ""))
    return names


def test_build_http_reads_the_two_switches_off_and_uses_the_transport_given():
    transport = Transport()
    http = build_http(transport.transport)

    assert isinstance(http, openai.DefaultAsyncHttpxClient)
    assert http.trust_env is False
    assert http.follow_redirects is False
    asyncio.run(transport.post(http))
    assert [request.url for request in transport.requests] == [httpx2.URL(URL)]


def test_the_hook_is_on_and_keeps_only_the_allowed_headers():
    transport = Transport()
    http = build_http(transport.transport)
    (hook,) = http.event_hooks["request"]

    # Called as a function, on a request that carries what the SDK adds.
    request = httpx2.Request(
        "POST",
        URL,
        json={"a": 1},
        headers={
            "Accept": "application/json",
            "X-Stainless-Lang": "python",
            "OpenAI-Organization": "org-personal",
            "Authorization": "Bearer k",
        },
    )
    asyncio.run(hook(request))
    assert set(request.headers.keys()) <= ALLOWED_HEADERS
    assert request.headers["authorization"] == "Bearer k"
    assert "content-length" in request.headers

    # And on the way out: the transport receives only what the allowlist names.
    asyncio.run(
        transport.post(
            http, headers={"X-Stainless-Lang": "python", "OpenAI-Project": "p"}
        )
    )
    (sent,) = transport.requests
    assert set(sent.headers.keys()) <= ALLOWED_HEADERS
    assert "x-stainless-lang" not in sent.headers
    assert "openai-project" not in sent.headers


def test_the_names_the_module_overrides_exist():
    for name in SDK_EXCEPTIONS:
        exception = getattr(openai, name)
        assert issubclass(exception, openai.OpenAIError), name
    for exception in GRAPHITI_EXCEPTIONS:
        assert issubclass(exception, Exception), exception

    assert inspect.isclass(OpenAIGenericClient)
    assert issubclass(OpenAIGenericClient, LLMClient)
    assert {"config", "client", "structured_output_mode"} <= set(
        inspect.signature(OpenAIGenericClient.__init__).parameters
    )
    assert {"messages", "response_model", "max_tokens"} <= set(
        inspect.signature(OpenAIGenericClient.generate_response).parameters
    )
    assert inspect.isclass(LLMConfig)
    assert {"api_key", "model", "base_url"} <= set(
        inspect.signature(LLMConfig.__init__).parameters
    )

    # Defined on the base class alone, so a subclass's own definition is the one called.
    method = LLMClient.__dict__["_generate_response_with_retry"]
    assert asyncio.iscoroutinefunction(method)
    assert "_generate_response_with_retry" not in OpenAIGenericClient.__dict__


def test_the_cloud_bound_sits_below_the_engines():
    engine_bound = AskSettings.model_fields["answer_timeout_seconds"].default

    assert CLOUD_TIMEOUT_SECONDS < engine_bound


def test_an_error_body_graphiti_logs_reaches_no_handler(capsys):
    setup_logging(AppSettings())
    recording = RecordingHandler()
    root = logging.getLogger()
    root.addHandler(recording)

    def refuse(**kwargs) -> httpx2.Response:
        raise openai.APIStatusError(
            f"Error code: 400 - {MARKER}",
            response=httpx2.Response(400, request=httpx2.Request("POST", URL)),
            body={"error": MARKER},
        )

    try:
        completions = SimpleNamespace(create=refuse)
        llm = OpenAIGenericClient(
            config=LLMConfig(api_key="k", model="cloud-model", base_url=BASE_URL),
            client=SimpleNamespace(chat=SimpleNamespace(completions=completions)),
        )

        # The line Graphiti writes before it raises again: the sentinel is in it.
        with pytest.raises(openai.APIStatusError):
            asyncio.run(
                llm._generate_response([Message(role="user", content="q")], model=None)
            )

        assert MARKER not in "".join(
            str(record.getMessage()) for record in recording.records
        )
        assert MARKER not in capsys.readouterr().err

        # The same text on a logger that is not cut off does arrive, so nothing
        # above passed for the wrong reason.
        logging.getLogger("memory_of_you.premise").error(MARKER)
        assert MARKER in "".join(
            str(record.getMessage()) for record in recording.records
        )
    finally:
        root.removeHandler(recording)


def test_the_two_constants_are_the_contracts():
    assert CLOUD_TIMEOUT_SECONDS == CONTRACT_TIMEOUT_SECONDS
    assert ALLOWED_HEADERS == CONTRACT_HEADERS
    assert isinstance(ALLOWED_HEADERS, frozenset)


def test_cloud_imports_nothing_of_api_or_ask():
    for name in imported_names(Path(cloud.__file__)):
        # `..api.app` and `memory_of_you.api.app` both read as `api` here.
        bare = name.lstrip(".").removeprefix("memory_of_you.")
        assert bare.split(".")[0] not in {"api", "ask"}, name
