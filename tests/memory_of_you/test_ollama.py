"""Tests for memory_of_you.ollama, the check that says whether Ollama answers and which models it lacks, and for the shared skip that guards the tests needing Ollama."""

import socket
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

from memory_of_you.ollama import OllamaStatus, check_ollama
from memory_of_you.settings import AppSettings
from tests.conftest import ollama_answers

pytest_plugins = "pytester"

# Only root could listen on this loopback port, so nothing does. Every request
# goes to a transport built by the test and this URL is never contacted: a test
# that forgot its transport would read an unreachable status and fail.
OLLAMA_URL = "http://127.0.0.1:1"
VERSION_PATH = "/api/version"
TAGS_PATH = "/api/tags"
FIVE_SECONDS = {"connect": 5.0, "read": 5.0, "write": 5.0, "pool": 5.0}
INSTALLED = ("llama3.2:3b", "nomic-embed-text:latest")


class FakeOllama(httpx.BaseTransport):
    """Answers each request the way its script says, and remembers the requests it took."""

    def __init__(self, script: dict[str, httpx.Response | Exception]) -> None:
        self._mock = httpx.MockTransport(_answering(script))
        self.requests: list[httpx.Request] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self._mock.handle_request(request)


def _answering(
    script: dict[str, httpx.Response | Exception],
) -> Callable[[httpx.Request], httpx.Response]:
    def answer(request: httpx.Request) -> httpx.Response:
        outcome = script[request.url.path]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    return answer


def healthy(listed: Sequence[str] = INSTALLED) -> dict[str, httpx.Response]:
    """The answers the Ollama server gives when it runs and has these models."""
    return {
        VERSION_PATH: httpx.Response(200, json={"version": "0.12.6"}),
        TAGS_PATH: httpx.Response(
            200, json={"models": [{"name": name, "size": 2} for name in listed]}
        ),
    }


def unreachable(*models: str) -> OllamaStatus:
    return OllamaStatus(
        is_reachable=False,
        version=None,
        installed_models=frozenset(),
        missing_models=models,
    )


@pytest.fixture
def settings() -> AppSettings:
    return AppSettings(ollama_url=OLLAMA_URL)


def test_a_reachable_ollama_reports_its_version_and_models(settings):
    ollama = FakeOllama(healthy())

    status = check_ollama(settings, ["llama3.2:3b", "absent"], transport=ollama)

    assert status == OllamaStatus(
        is_reachable=True,
        version="0.12.6",
        installed_models=frozenset(INSTALLED),
        missing_models=("absent",),
    )


def test_without_requested_models_nothing_is_missing(settings):
    status = check_ollama(settings, transport=FakeOllama(healthy()))

    assert status.missing_models == ()


def test_both_calls_go_to_the_configured_endpoint_with_a_five_second_timeout(
    settings,
):
    ollama = FakeOllama(healthy())

    check_ollama(settings, transport=ollama)

    assert [str(request.url) for request in ollama.requests] == [
        f"{OLLAMA_URL}{VERSION_PATH}",
        f"{OLLAMA_URL}{TAGS_PATH}",
    ]
    timeouts = [request.extensions["timeout"] for request in ollama.requests]
    assert timeouts == [FIVE_SECONDS, FIVE_SECONDS]


@pytest.mark.parametrize("failing", [VERSION_PATH, TAGS_PATH])
def test_a_transport_error_means_unreachable(settings, failing):
    script = healthy()
    script[failing] = httpx.ConnectError("connection refused")

    status = check_ollama(settings, ["llama3.2:3b"], transport=FakeOllama(script))

    assert status == unreachable("llama3.2:3b")


@pytest.mark.parametrize(("failing", "code"), [(VERSION_PATH, 500), (TAGS_PATH, 404)])
def test_a_non_2xx_answer_means_unreachable(settings, failing, code):
    script = healthy()
    script[failing] = httpx.Response(code)

    status = check_ollama(settings, ["llama3.2:3b"], transport=FakeOllama(script))

    assert status == unreachable("llama3.2:3b")


@pytest.mark.parametrize(
    ("requested", "listed", "missing"),
    [
        ("llama3", ["llama3"], ()),
        ("llama3", ["llama3:latest"], ()),
        ("llama3", ["llama3:8b"], ("llama3",)),
        ("llama3", ["LLAMA3:latest"], ("llama3",)),
        ("llama3:8b", ["llama3:8b"], ()),
        ("llama3:8b", ["llama3"], ("llama3:8b",)),
        ("llama3:latest", ["llama3:latest"], ()),
        ("llama3", [], ("llama3",)),
    ],
)
def test_a_model_is_present_under_its_name_or_with_latest_appended(
    settings, requested, listed, missing
):
    status = check_ollama(settings, [requested], transport=FakeOllama(healthy(listed)))

    assert status.is_reachable is True
    assert status.missing_models == missing


def test_missing_models_keep_the_request_order_and_name_each_one_once_asked(settings):
    ollama = FakeOllama(healthy(["second", "fourth"]))

    status = check_ollama(
        settings, ["first", "second", "third", "fourth"], transport=ollama
    )

    assert status.missing_models == ("first", "third")


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b"\xff",
        b"[]",
        b"null",
        b'{"version": 12}',
        b'{"version": "0.12.6", "models": "llama3"}',
        b'{"version": "0.12.6", "models": [1]}',
        b'{"version": "0.12.6", "models": [{"name": 1}]}',
        b'{"version": "0.12.6", "models": [{"size": 1}]}',
    ],
)
def test_a_malformed_answer_means_unreachable_and_never_raises(settings, body):
    # Ollama's answers are a trust boundary: whatever comes back, the check reports.
    answer = httpx.Response(200, content=body)
    ollama = FakeOllama({VERSION_PATH: answer, TAGS_PATH: answer})

    status = check_ollama(settings, ["llama3.2:3b"], transport=ollama)

    assert status == unreachable("llama3.2:3b")


@pytest.mark.parametrize("ollama_url", ["http://localhost:notaport", "http://[::1"])
def test_an_endpoint_httpx_rejects_means_unreachable_and_never_raises(ollama_url):
    # Settings accept any http:// or https:// value, so httpx is the first to object.
    settings = AppSettings(ollama_url=ollama_url)

    status = check_ollama(settings, ["llama3.2:3b"], transport=FakeOllama(healthy()))

    assert status == unreachable("llama3.2:3b")


SHARED_CONFTEST = (Path(__file__).resolve().parents[1] / "conftest.py").read_text()

NEEDS_OLLAMA_TEST = """
import pytest


@pytest.mark.parametrize("n", [1, 2])
def test_needs_ollama(needs_ollama, n):
    assert n > 0
"""


@pytest.fixture
def project(pytester: pytest.Pytester) -> None:
    """The smallest project that can need Ollama: our shared conftest and one such test."""
    pytester.makeconftest(SHARED_CONFTEST)
    pytester.makepyfile(test_needs_ollama=NEEDS_OLLAMA_TEST)


@contextmanager
def refusing_url() -> Iterator[str]:
    """A loopback port that is bound but never listens, so every connection is refused."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        yield f"http://127.0.0.1:{probe.getsockname()[1]}"


@contextmanager
def silent_url() -> Iterator[str]:
    """A loopback port that takes every connection and never answers it."""
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        yield f"http://127.0.0.1:{listener.getsockname()[1]}"


class AnyAnswer(BaseHTTPRequestHandler):
    """Answers every request with an empty 200, as an HTTP server that is there would."""

    def do_GET(self) -> None:
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args: object) -> None:
        pass


@contextmanager
def answering_url() -> Iterator[str]:
    """A loopback HTTP server that answers every request, on a thread of its own."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), AnyAnswer)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def test_each_ollama_test_is_skipped_with_a_reason_when_nothing_answers(
    pytester, project, monkeypatch
):
    with refusing_url() as url:
        monkeypatch.setenv("MOY_OLLAMA_URL", url)
        result = pytester.runpytest_subprocess("-rs")

    result.assert_outcomes(skipped=2)
    result.stdout.fnmatch_lines(["*Ollama does not answer within one second*"])


def test_an_ollama_test_runs_when_the_endpoint_answers(pytester, project, monkeypatch):
    with answering_url() as url:
        monkeypatch.setenv("MOY_OLLAMA_URL", url)
        result = pytester.runpytest_subprocess("-rs")

    result.assert_outcomes(passed=2)


def test_the_probe_gives_up_after_one_second():
    with silent_url() as url:
        started = time.monotonic()
        answers = ollama_answers(AppSettings(ollama_url=url))
        elapsed = time.monotonic() - started

    assert answers is False
    # Under three seconds rules out httpx's own default of five.
    assert 1.0 <= elapsed < 3.0
