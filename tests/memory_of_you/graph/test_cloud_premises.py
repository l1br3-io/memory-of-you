"""Premises the cloud completer stands on, each proven on the installed libraries before anything is built on it (SPEC-cloud-llm.md, Testing strategy)."""

import ast
import asyncio
import inspect
import json
import logging
import os
import subprocess
import sys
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
from tests.memory_of_you.fakes.cloud import (
    KEY,
    LOCAL_MODEL,
    MODEL,
    PROVIDER,
    QUESTION,
    make_key,
)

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


# ---- Premise 3: the environment stays out ----

# Every variable the SDK reads, as SPEC-cloud-llm.md lists them. Each is set
# to a sentinel of its own in the child's shell, except `OPENAI_LOG`, which
# is the SDK's logging switch.
SHELL_VARIABLES = (
    "OPENAI_API_KEY",
    "OPENAI_ADMIN_KEY",
    "OPENAI_ORG_ID",
    "OPENAI_PROJECT_ID",
    "OPENAI_WEBHOOK_SECRET",
    "OPENAI_BASE_URL",
    "OPENAI_CUSTOM_HEADERS",
    "OPENAI_LOG",
    "OPENAI_API_TYPE",
    "OPENAI_API_VERSION",
    "AZURE_OPENAI_ENDPOINT",
    "AZURE_OPENAI_API_KEY",
    "AZURE_OPENAI_AD_TOKEN",
    "AWS_BEARER_TOKEN_BEDROCK",
    "AWS_BEDROCK_BASE_URL",
    "AWS_REGION",
    "AWS_DEFAULT_REGION",
    "GOOGLE_CLOUD_PROJECT",
    "GOOGLE_CLOUD_LOCATION",
)
SHELL_SENTINELS = {name: f"MARKER-shell-{name}-b3e1" for name in SHELL_VARIABLES}
ENVIRONMENT = dict(SHELL_SENTINELS, OPENAI_LOG="debug")
# Extra headers are `name: value` lines to the SDK: one it should not carry,
# and an Authorization it should not take.
ENVIRONMENT["OPENAI_CUSTOM_HEADERS"] = (
    f"X-Shell-Sentinel: {SHELL_SENTINELS['OPENAI_CUSTOM_HEADERS']}\n"
    f"Authorization: Bearer {SHELL_SENTINELS['OPENAI_CUSTOM_HEADERS']}"
)
REPLY = "MARKER-reply-8d4a"
CHANNEL = "MARKER-channel-5c2b"

# A process readied as an entry point readies one, with every variable of the
# shell set, logging at DEBUG, the guard installed: one call answered and one
# refused, through the real completer on a transport that answers. The report
# goes to stdout; the log goes to stderr, as it does in production.
ENVIRONMENT_CHILD = """
import asyncio
import json
import logging
import sys

import httpx2
from pydantic import BaseModel

from memory_of_you.graph.cloud import CloudCompleter, CloudError, CloudSettings
from memory_of_you.guard import current_admission, prepare_process
from memory_of_you.settings import AppSettings

markers = json.loads(sys.argv[1])


class Draft(BaseModel):
    answer: str


class Recording(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())


async def main():
    requests = []

    def answer(request):
        requests.append(
            {
                "method": request.method,
                "url": str(request.url),
                "headers": {name: request.headers[name] for name in request.headers},
                "body": request.content.decode("utf-8"),
            }
        )
        if len(requests) == 1:
            content = json.dumps({"answer": markers["reply"]})
            return httpx2.Response(
                200, json={"choices": [{"message": {"content": content}}]}
            )
        return httpx2.Response(
            400,
            json={"error": {"message": markers["provider"] + " the provider's own words"}},
        )

    async def no_lookup(host, port):
        return frozenset({"192.0.2.9"})

    prepare_process(AppSettings())
    recording = Recording()
    logging.getLogger().addHandler(recording)
    # A DEBUG line of our own, to show that a DEBUG record would be seen.
    logging.getLogger("memory_of_you.premise").debug(markers["channel"])

    built = CloudCompleter(
        CloudSettings(), resolve=no_lookup, transport=httpx2.MockTransport(answer)
    )
    messages = [
        ("system", "You answer from the messages given."),
        ("user", markers["question"]),
    ]
    outcomes = []
    admissions = []
    for _ in range(2):
        try:
            reply = await built.complete_json(
                messages, Draft, model=markers["local_model"], max_tokens=77
            )
            outcomes.append({"answered": True, "answer": reply.answer})
        except CloudError as error:
            outcomes.append({"answered": False, "code": error.code})
        admissions.append(current_admission() is None)
    print(
        json.dumps(
            {
                "requests": requests,
                "outcomes": outcomes,
                "admissions": admissions,
                "log": recording.lines,
            }
        )
    )


asyncio.run(main())
"""


def test_premise_3_with_every_variable_the_sdk_reads_set_nothing_of_the_shell_leaves(
    tmp_path,
):
    data_dir = tmp_path / "data"
    make_key(data_dir)
    markers = {
        "key": KEY,
        "local_model": LOCAL_MODEL,
        "question": QUESTION,
        "reply": REPLY,
        "provider": PROVIDER,
        "channel": CHANNEL,
    }
    completed = subprocess.run(
        [sys.executable, "-I", "-c", ENVIRONMENT_CHILD, json.dumps(markers)],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
        env={
            **os.environ,
            **ENVIRONMENT,
            "MOY_LOG_LEVEL": "DEBUG",
            "MOY_DATA_DIR": str(data_dir),
            "MOY_CLOUD_LLM_BASE_URL": BASE_URL,
            "MOY_CLOUD_LLM_MODEL": MODEL,
        },
    )
    assert completed.returncode == 0, completed.stderr
    report = json.loads(completed.stdout)

    # Two calls went through the completer: one answered, one refused by the
    # provider's 400, each leaving no admission open.
    assert report["outcomes"] == [
        {"answered": True, "answer": REPLY},
        {"answered": False, "code": "CLOUD_BAD_REQUEST"},
    ]
    assert report["admissions"] == [True, True]

    assert len(report["requests"]) == 2
    for sent in report["requests"]:
        assert (sent["method"], sent["url"]) == ("POST", URL)
        assert set(sent["headers"]) <= ALLOWED_HEADERS
        assert sent["headers"]["authorization"] == f"Bearer {KEY}"
        # The question leaves, as it does by design; nothing of the shell does.
        assert QUESTION in sent["body"]
        for sentinel in SHELL_SENTINELS.values():
            assert sentinel not in sent["url"]
            assert sentinel not in sent["body"]
        for marker in (LOCAL_MODEL, REPLY):
            assert marker not in sent["body"]
        assert "x-shell-sentinel" not in sent["headers"]

    # The log channel is open at DEBUG, so a line that should not exist is seen.
    assert CHANNEL in completed.stderr
    assert CHANNEL in report["log"]
    printed = "\n".join([completed.stderr, *report["log"]])
    for marker in (
        KEY,
        LOCAL_MODEL,
        QUESTION,
        REPLY,
        PROVIDER,
        *SHELL_SENTINELS.values(),
    ):
        assert marker not in printed
    assert "cloud.call ok requests=1" in completed.stderr
    assert "cloud.call failed requests=1 code=CLOUD_BAD_REQUEST" in completed.stderr
