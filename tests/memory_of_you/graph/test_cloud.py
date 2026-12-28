"""Tests for memory_of_you.graph.cloud: the cloud completer's state, what its one request holds, and the key's one place in a whole run through the API."""

import asyncio
import json
import logging
import socket
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import asdict

import pytest
from fastapi.testclient import TestClient

from memory_of_you.api import app as app_module
from memory_of_you.api.app import create_app
from memory_of_you.api.settings import ApiSettings
from memory_of_you.api.token import read_token
from memory_of_you.ask import Answer
from memory_of_you.ask.settings import AskSettings
from memory_of_you.graph import GraphWithCloud
from memory_of_you.graph.cloud import (
    ALLOWED_HEADERS,
    CLOUD_TIMEOUT_SECONDS,
    CloudHealth,
    CloudSettings,
    resolve,
    split_base_url,
)
from memory_of_you.graph.cloud_key import KEY_FILE_NAME, KeyFileError, read_key
from memory_of_you.logging_setup import setup_logging
from memory_of_you.ollama import OllamaStatus
from tests.memory_of_you.fakes.cloud import (
    BASE_URL,
    HOST,
    KEY,
    LOCAL_MODEL,
    MESSAGES,
    MODEL,
    QUESTION,
    READY,
    Draft,
    ask,
    completer,
    make_key,
)
from tests.memory_of_you.fakes.graph import FakeGraph

PATH_MARKER = "MARKER-path-4b7d"


def warned(caplog) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.levelno == logging.WARNING
    ]


# ---- Ready or not ----


def test_with_neither_setting_the_state_is_off(tmp_path):
    built, _, lookup = completer(tmp_path)

    assert built.state() == CloudHealth("OFF", None, None, ())
    assert lookup.calls == []


def test_ready_when_both_settings_follow_their_rules_and_the_key_file_its(tmp_path):
    make_key(tmp_path)
    built, transport, lookup = completer(
        tmp_path, cloud_llm_base_url=BASE_URL, cloud_llm_model=MODEL
    )

    assert built.state() == CloudHealth("READY", MODEL, HOST, ())
    assert lookup.calls == []
    assert transport.requests == []


@pytest.mark.parametrize(
    ("settings", "missing"),
    [
        ({"cloud_llm_model": MODEL}, ("base_url", "key")),
        ({"cloud_llm_base_url": BASE_URL}, ("model", "key")),
        ({"cloud_llm_base_url": BASE_URL, "cloud_llm_model": ""}, ("model", "key")),
        ({"cloud_llm_base_url": BASE_URL, "cloud_llm_model": "  "}, ("model", "key")),
    ],
    ids=["a model alone", "an address alone", "an empty model", "a blank model"],
)
def test_otherwise_not_ready_with_missing_naming_what_is_wrong_each_once_in_order(
    tmp_path, settings, missing
):
    built, _, _ = completer(tmp_path, **settings)

    # A blank model is no model: the health carries its name only when it is set.
    # The host is carried whenever the address follows its rule, ready or not.
    named = (settings.get("cloud_llm_model") or "").strip() or None
    host = HOST if "cloud_llm_base_url" in settings else None
    assert built.state() == CloudHealth("NOT_READY", named, host, missing)


def test_without_the_key_file_missing_names_the_key_alone(tmp_path):
    built, _, _ = completer(
        tmp_path, cloud_llm_base_url=BASE_URL, cloud_llm_model=MODEL
    )

    assert built.state() == CloudHealth("NOT_READY", MODEL, HOST, ("key",))


def test_a_key_file_that_breaks_a_rule_is_not_ready_naming_the_key(tmp_path):
    make_key(tmp_path, f"{KEY} with a space")
    built, _, _ = completer(
        tmp_path, cloud_llm_base_url=BASE_URL, cloud_llm_model=MODEL
    )

    assert built.state() == CloudHealth("NOT_READY", MODEL, HOST, ("key",))


# ---- The first test of the area: the base URL's rule ----


@pytest.mark.parametrize(
    "url",
    [
        "http://cloud.example/v1",
        "https://user:secret@cloud.example/v1",
        "https://cloud.example/v1?api-key=secret",
        "https://cloud.example/v1#frag",
        "ftp://cloud.example/v1",
        "https://cloud.example:port/v1",
        "https://cloud_example.com/v1",
        "cloud.example/v1",
        "https:///v1",
        "https://cloud.example/v1//x",
        "https://cloud.example/v1 with a space",
    ],
    ids=[
        "http off loopback",
        "user information",
        "a query",
        "a fragment",
        "another scheme",
        "a port that is not one",
        "an underscore in the host",
        "no scheme",
        "no host",
        "an empty path segment",
        "a space in the path",
    ],
)
def test_a_base_url_that_breaks_its_rule_is_not_ready_naming_base_url(tmp_path, url):
    make_key(tmp_path)
    built, _, lookup = completer(
        tmp_path, cloud_llm_base_url=url, cloud_llm_model=MODEL
    )

    assert built.state() == CloudHealth("NOT_READY", MODEL, None, ("base_url",))
    assert lookup.calls == []
    with pytest.raises(ValueError):
        split_base_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8080/v1",
        "http://localhost:11434/v1",
        "http://[::1]:8080/v1",
        "http://127.9.9.9/v1",
    ],
)
def test_plain_http_on_loopback_is_within_the_rule(tmp_path, url):
    make_key(tmp_path)
    built, _, _ = completer(tmp_path, cloud_llm_base_url=url, cloud_llm_model=MODEL)

    assert built.state().state == "READY"


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (
            "https://cloud.example/v1",
            ("cloud.example", 443, "https://cloud.example/v1"),
        ),
        (
            "https://cloud.example/v1/",
            ("cloud.example", 443, "https://cloud.example/v1"),
        ),
        (
            "https://Cloud.Example:8443/v1",
            ("cloud.example", 8443, "https://cloud.example:8443/v1"),
        ),
        ("https://cloud.example", ("cloud.example", 443, "https://cloud.example")),
        ("https://cloud.example/", ("cloud.example", 443, "https://cloud.example")),
        ("http://127.0.0.1:8080", ("127.0.0.1", 8080, "http://127.0.0.1:8080")),
        ("http://[::1]:8080/v1", ("::1", 8080, "http://[::1]:8080/v1")),
        ("http://[::1]/v1", ("::1", 80, "http://[::1]/v1")),
    ],
)
def test_split_base_url_gives_the_host_the_port_and_the_base(url, expected):
    assert split_base_url(url) == expected


# ---- Never raises, resolves no name, sends nothing ----


def test_state_never_raises_and_resolves_no_name_and_sends_nothing(
    tmp_path, monkeypatch
):
    def no_lookup(*args, **kwargs):
        raise AssertionError("state() resolved a name")

    monkeypatch.setattr(socket, "getaddrinfo", no_lookup)
    make_key(tmp_path)
    for settings in [
        {},
        {"cloud_llm_base_url": BASE_URL},
        {"cloud_llm_base_url": BASE_URL, "cloud_llm_model": MODEL},
        {"cloud_llm_base_url": "http://[not-an-address/v1", "cloud_llm_model": MODEL},
    ]:
        built, transport, lookup = completer(tmp_path, **settings)
        for _ in range(2):
            assert built.state().state in {"OFF", "NOT_READY", "READY"}
        assert lookup.calls == []
        assert transport.requests == []


def test_an_unexpected_failure_in_state_is_not_ready_and_never_raises(tmp_path, caplog):
    def exploding(data_dir):
        raise RuntimeError("a failure no rule foresaw")

    make_key(tmp_path)
    built, _, _ = completer(
        tmp_path, read=exploding, cloud_llm_base_url=BASE_URL, cloud_llm_model=MODEL
    )
    with caplog.at_level(logging.WARNING):
        health = built.state()

    assert health == CloudHealth("NOT_READY", MODEL, HOST, ("key",))
    warnings = "".join(warned(caplog))
    assert "RuntimeError" in warnings
    assert KEY not in warnings


def test_health_carries_the_host_and_never_the_path_or_the_key(tmp_path):
    make_key(tmp_path)
    built, _, _ = completer(
        tmp_path,
        cloud_llm_base_url=f"https://{HOST}/{PATH_MARKER}",
        cloud_llm_model=MODEL,
    )

    health = built.state()

    assert health.host == HOST
    assert health.model == MODEL
    assert KEY not in repr(asdict(health))
    assert PATH_MARKER not in repr(asdict(health))
    assert not hasattr(health, "key")


def test_a_key_file_others_can_read_is_warned_of_once_through_the_state(
    tmp_path, caplog
):
    make_key(tmp_path).chmod(0o640)
    built, _, _ = completer(
        tmp_path, cloud_llm_base_url=BASE_URL, cloud_llm_model=MODEL
    )
    with caplog.at_level(logging.WARNING):
        for _ in range(3):
            assert built.state().state == "READY"

    assert warned(caplog) == [f"cloud.key_file={KEY_FILE_NAME} mode=0640"]


def test_with_the_key_file_absent_nothing_is_made_and_no_directory_written(tmp_path):
    data_dir = tmp_path / "data"
    built, _, _ = completer(
        data_dir, cloud_llm_base_url=BASE_URL, cloud_llm_model=MODEL
    )

    assert built.state() == CloudHealth("NOT_READY", MODEL, HOST, ("key",))
    assert not data_dir.exists()

    data_dir.mkdir()
    built, _, _ = completer(
        data_dir, cloud_llm_base_url=BASE_URL, cloud_llm_model=MODEL
    )
    assert built.state().missing == ("key",)
    assert list(data_dir.iterdir()) == []
    with pytest.raises(KeyFileError):
        read_key(data_dir)


def test_the_settings_read_the_two_variables(tmp_path, monkeypatch):
    assert CloudSettings(data_dir=tmp_path).cloud_llm_output == "json_schema"
    monkeypatch.setenv("MOY_CLOUD_LLM_BASE_URL", BASE_URL)
    monkeypatch.setenv("MOY_CLOUD_LLM_MODEL", MODEL)
    monkeypatch.setenv("MOY_CLOUD_LLM_OUTPUT", "json_object")

    settings = CloudSettings(data_dir=tmp_path)

    assert settings.cloud_llm_base_url == BASE_URL
    assert settings.cloud_llm_model == MODEL
    assert settings.cloud_llm_output == "json_object"
    with pytest.raises(ValueError):
        CloudSettings(data_dir=tmp_path, cloud_llm_output="yaml")


# ---- The module's own name lookup ----


def test_resolve_asks_the_system_for_the_addresses_of_the_host_and_its_port(
    monkeypatch,
):
    asked = []

    def getaddrinfo(host, port, family, type_):
        asked.append((host, port, family, type_))
        return [
            (
                socket.AF_INET6,
                socket.SOCK_STREAM,
                6,
                "",
                ("2606:4700::6810:85e5", 443, 0, 0),
            ),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.9", 443)),
        ]

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)

    assert asyncio.run(resolve(HOST, 443)) == frozenset(
        {"2606:4700::6810:85e5", "192.0.2.9"}
    )
    assert asked == [(HOST, 443, 0, socket.SOCK_STREAM)]


def test_resolve_raises_the_system_error_when_the_name_does_not_resolve(monkeypatch):
    def nowhere(*args):
        raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")

    monkeypatch.setattr(socket, "getaddrinfo", nowhere)

    with pytest.raises(OSError):
        asyncio.run(resolve("nowhere.example", 443))


# ---- What the request holds: Premise 1 ----


def test_premise_1_the_request_as_the_transport_receives_it(tmp_path):
    make_key(tmp_path)
    built, transport, _ = completer(
        tmp_path, cloud_llm_base_url=BASE_URL, cloud_llm_model=MODEL
    )

    asyncio.run(ask(built))

    assert len(transport.requests) == 1
    request = transport.requests[0]
    assert request.method == "POST"
    assert str(request.url) == f"{BASE_URL}/chat/completions"
    # A key this spec does not list means the list of what leaves is wrong.
    body = transport.body()
    assert set(body) == {
        "model",
        "messages",
        "max_tokens",
        "response_format",
        "temperature",
    }
    assert body["model"] == MODEL
    assert body["max_tokens"] == 77
    assert body["temperature"] == 1
    assert [message["role"] for message in body["messages"]] == ["system", "user"]
    # The second message is the question as it was given; the first is the
    # system text with Graphiti's sentence added under it.
    assert body["messages"][1]["content"] == QUESTION
    assert body["messages"][0]["content"].startswith(MESSAGES[0][1])
    assert body["messages"][0]["content"] != MESSAGES[0][1]
    assert body["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "Draft", "schema": Draft.model_json_schema()},
    }


def test_in_json_object_mode_the_schema_travels_in_the_second_message(tmp_path):
    make_key(tmp_path)
    built, transport, _ = completer(
        tmp_path,
        cloud_llm_base_url=BASE_URL,
        cloud_llm_model=MODEL,
        cloud_llm_output="json_object",
    )

    asyncio.run(ask(built))

    body = transport.body()
    assert body["response_format"] == {"type": "json_object"}
    second = body["messages"][1]["content"]
    assert second.startswith(QUESTION)
    assert "Draft" not in body["messages"][0]["content"]
    assert json.dumps(Draft.model_json_schema()) in second


def test_the_request_carries_the_allowed_headers_only_and_the_cloud_timeout(tmp_path):
    make_key(tmp_path)
    built, transport, _ = completer(
        tmp_path, cloud_llm_base_url=BASE_URL, cloud_llm_model=MODEL
    )

    asyncio.run(ask(built))

    request = transport.requests[0]
    assert set(request.headers) <= ALLOWED_HEADERS
    assert request.headers["authorization"] == f"Bearer {KEY}"
    bound = CLOUD_TIMEOUT_SECONDS
    assert request.extensions["timeout"] == {
        "connect": bound,
        "read": bound,
        "write": bound,
        "pool": bound,
    }


def test_the_local_models_name_is_left_at_the_completer_and_never_sent(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("MOY_ANSWER_MODEL", LOCAL_MODEL)
    # The engine hands complete_json the name it reads from this variable.
    engine_model = AskSettings().answer_model
    assert engine_model == LOCAL_MODEL
    make_key(tmp_path)
    built, transport, _ = completer(
        tmp_path, cloud_llm_base_url=BASE_URL, cloud_llm_model=MODEL
    )

    asyncio.run(built.complete_json(MESSAGES, Draft, model=engine_model, max_tokens=77))

    assert transport.body()["model"] == MODEL
    for request in transport.requests:
        assert LOCAL_MODEL not in request.content.decode()


# ---- The whole run, through the API: the key in one place ----


class AskingEngine:
    """The engine as far as the cloud is concerned: it asks the graph it was given for one completion, as the real one does, and answers from the reply."""

    def __init__(self) -> None:
        self.graphs: list[object] = []

    async def __call__(self, question, graph, settings) -> Answer:
        self.graphs.append(graph)
        reply = await graph.complete_json(
            MESSAGES, Draft, model=LOCAL_MODEL, max_tokens=77
        )
        return Answer(is_refused=False, text=reply.answer, citations=(), reason=None)


@asynccontextmanager
async def a_fake_graph(settings) -> AsyncIterator[FakeGraph]:
    """The app's graph opener, handing it the fake graph."""
    yield FakeGraph()


def ollama_up(settings, models: Sequence[str] = ()) -> OllamaStatus:
    """The Ollama check, answering for an Ollama that runs: nothing here reaches Ollama."""
    return OllamaStatus(True, "0.12.6", frozenset({"deepseek-r1:7b"}), ())


@pytest.mark.parametrize("level", ["INFO", "DEBUG"])
def test_through_the_api_the_key_is_in_one_place_of_the_whole_run(
    tmp_path, monkeypatch, caplog, level
):
    """A ticked question, from the page's health read to its answer, with the logs as the entry point sets them at this level.

    The key goes to the provider in the one request's `Authorization` header
    and reaches no other place: no log record, no reply to the page, nothing
    the page sent.
    """
    make_key(tmp_path)
    built, transport, _ = completer(tmp_path, **READY)
    settings = ApiSettings(data_dir=tmp_path, web_dist=None, log_level=level)
    # An entry point readies a process once, with the guard among it; a test
    # process is not that process. Its logging is set up here as it would be.
    monkeypatch.setattr(app_module, "prepare_process", lambda settings: None)
    engine = AskingEngine()
    app = create_app(
        settings,
        open_graph=a_fake_graph,
        engine=engine,
        check_ollama=ollama_up,
        cloud=built,
    )
    setup_logging(settings)

    with (
        caplog.at_level(level),
        TestClient(app, base_url="http://127.0.0.1") as client,
    ):
        client.headers["Authorization"] = f"Bearer {read_token(tmp_path)}"
        health = client.get("/api/health")
        answer = client.post(
            "/api/answers", json={"question": QUESTION, "useCloud": True}
        )

    assert health.status_code == 200
    assert health.json()["cloud"] == {
        "state": "READY",
        "model": MODEL,
        "host": HOST,
        "missing": [],
    }
    assert answer.status_code == 200
    assert answer.json()["status"] == "ANSWERED"
    assert answer.json()["model"] == {"kind": "cloud", "name": MODEL}
    assert isinstance(engine.graphs[0], GraphWithCloud)
    [request] = transport.requests

    # Every place the key could have reached besides its file.
    places = [
        f"the request's {name} header"
        for name, value in request.headers.items()
        if KEY in value
    ]
    places += [
        f"a log line of {record.name} at {record.levelname}"
        for record in caplog.records
        if KEY in record.getMessage()
    ]
    for name, response in (("the health read", health), ("the answer", answer)):
        if KEY in response.text:
            places.append(f"the reply to {name}")
    places += [
        f"the page's {name} header"
        for name, value in client.headers.items()
        if KEY in value
    ]
    assert places == ["the request's authorization header"]
    assert request.headers["authorization"] == f"Bearer {KEY}"
