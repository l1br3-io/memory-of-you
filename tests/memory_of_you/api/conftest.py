"""Shared fixtures for the api tests: an app wired to the fake graph and a faked Ollama check, served through a TestClient."""

import os
import re
import time
from collections.abc import AsyncIterator, Iterator, Sequence
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from memory_of_you.api import app as app_module
from memory_of_you.api.app import create_app
from memory_of_you.api.settings import ApiSettings
from memory_of_you.api.token import ensure_token, read_token
from memory_of_you.ask import Answer
from memory_of_you.graph import CloudCompleter, GraphError, GraphHealth, GraphSettings
from memory_of_you.ollama import check_ollama
from memory_of_you.settings import AppSettings, ensure_data_dir
from memory_of_you.tts.settings import TtsHealth
from tests.memory_of_you.fakes.graph import FakeGraph
from tests.memory_of_you.fakes.tts import FakeSynthesizer

BASE_URL = "http://127.0.0.1"
VERSION_PATH = "/api/version"
TAGS_PATH = "/api/tags"
QUESTION = {
    "question": "When did Anna move to Lisbon?"
}  # a request the endpoint accepts
JSON = {"content-type": "application/json"}
WAV = {"content-type": "audio/wav"}  # the one type the transcription route takes
BODY_LIMIT = 64 * 1024  # the default of `max_body_bytes`
TOO_LARGE = {
    "error": {"code": "PAYLOAD_TOO_LARGE", "message": "The request is too large."}
}
UPPER_SNAKE = re.compile(r"[A-Z]+(?:_[A-Z]+)*")
PAGE = "<!doctype html><title>Memory of You</title><h1>The built page</h1>"
SCRIPT = "console.log('the built page')"
DECOY = "<html>a file where an API route is</html>"
BUILD_404 = "<h1>the build's own 404 page</h1>"


def envelope(response) -> dict:
    """The `error` object of a failure, after checking the body is the one error shape and nothing more."""
    body = response.json()
    assert set(body) == {"error"}
    error = body["error"]
    assert set(error) == {"code", "message"}
    assert UPPER_SNAKE.fullmatch(error["code"])
    return error


@pytest.fixture(autouse=True)
def no_moy_variables(monkeypatch):
    """No MOY_* variable leaks in from the shell, and the cloud's one warning per process is one per test."""
    for name in list(os.environ):
        if name.startswith("MOY_"):
            monkeypatch.delenv(name)
    monkeypatch.setattr(app_module, "_not_ready_warned", False)


class Graph(FakeGraph):
    """The fake graph as the api tests use it: its health answers with `is_open`."""

    def __init__(self) -> None:
        super().__init__()
        self.is_open = True

    async def health(self) -> GraphHealth:
        return GraphHealth(is_open=self.is_open, storage_form=self.storage_form)


class GraphOpener:
    """The graph opener as the app calls it: hands out one fake graph and counts its openings and closings.

    `failing` makes an opening fail the way the real one does for a path that
    cannot hold a database.
    """

    def __init__(self, events: list[str]) -> None:
        self.events = events  # the test's timeline, shared with the app
        self.graph = Graph()
        self.failing = False

    def __call__(self, settings: GraphSettings):
        return self._open(settings)

    @asynccontextmanager
    async def _open(self, settings: GraphSettings) -> AsyncIterator[Graph]:
        if self.failing:
            raise GraphError(
                "GRAPH_OPEN_FAILED",
                "Opening the graph failed (RuntimeError).",
                "RuntimeError",
            )
        self.events.append("open")
        try:
            yield self.graph
        finally:
            self.events.append("close")


class FakeOllama(httpx.BaseTransport):
    """The network in place of Ollama, for the real `check_ollama`: answers like a running Ollama with `installed` models, or refuses every call.

    `requests` holds each call it took, and `delay` is how long each one takes.
    """

    def __init__(
        self,
        *,
        up: bool = True,
        installed: Sequence[str] = ("deepseek-r1:7b", "nomic-embed-text"),
        delay: float = 0.0,
    ) -> None:
        self.up = up
        self.installed = tuple(installed)
        self.delay = delay
        self.requests: list[httpx.Request] = []
        self.check = _Checking(self)

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.delay:
            time.sleep(self.delay)
        if not self.up:
            raise httpx.ConnectError("refused", request=request)
        if request.url.path == VERSION_PATH:
            return httpx.Response(200, json={"version": "0.12.6"})
        names = [{"name": name} for name in self.installed]
        return httpx.Response(200, json={"models": names})


class _Checking:
    """`check_ollama` bound to one `FakeOllama`; `asked` holds the models of each call."""

    def __init__(self, transport: FakeOllama) -> None:
        self._transport = transport
        self.asked: list[tuple[str, ...]] = []

    def __call__(self, settings, models: Sequence[str] = ()):
        self.asked.append(tuple(models))
        return check_ollama(settings, models, transport=self._transport)


async def no_engine(question: str, graph: Graph, settings: ApiSettings) -> Answer:
    """The engine of an app no test of this area calls: a call fails that test.

    The app turns the error into a 500 and logs `exception=AssertionError`, so
    the test sees the call as a status it did not expect, under that log line.
    Anything but an `Exception` would take the test client's portal down with
    it, and the test would fail with a message about the portal instead.
    """
    raise AssertionError("the engine was called")


def no_recognizer(settings) -> object:
    """The recognizer factory of an app no test of this area calls: a call fails that test, as `no_engine`'s does."""
    raise AssertionError("the recognizer was built")


class NoSynthesizer(FakeSynthesizer):
    """The synthesizer of an app no test of this area calls: a call fails that test, as `no_engine`'s does, while health reads it as OFF."""

    def __init__(self) -> None:
        super().__init__(health=TtsHealth("OFF", ("model", "tokens", "lexicon")))

    async def synthesize(self, text: str) -> bytes:
        raise AssertionError("the synthesizer was called")


class ScriptedEngine:
    """The engine as a test scripts it: records each question and the graph it was handed, then returns `outcome` or raises it.

    `calls` holds the questions it was asked, so a test can see it was not,
    and `graphs` the graph for each, the app's own or one wrapped for the
    cloud.
    """

    def __init__(self, outcome: Answer | Exception) -> None:
        self.outcome = outcome
        self.calls: list[str] = []
        self.graphs: list[Graph] = []

    async def __call__(
        self, question: str, graph: Graph, settings: ApiSettings
    ) -> Answer:
        self.calls.append(question)
        self.graphs.append(graph)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


class Clock:
    """A monotonic clock the test turns by hand: it reads `now`, which moves only when the test moves it."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class Api:
    """One app under test: the doubles it is wired to, a builder, and a client served by it."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        # Where the settings look for a built page; no build is there until a test makes one.
        self.build_dir = data_dir / "web-dist"
        self.events: list[str] = []  # what the lifespan did, in order
        self.prepared: list[ApiSettings] = []  # the settings prepare_process was given
        self.opener = GraphOpener(self.events)
        self.ollama = FakeOllama()
        self.engine = no_engine  # a test sets its own before `serving`
        self.recognizer = no_recognizer  # a test sets its own before `serving`
        self.synthesizer: FakeSynthesizer = NoSynthesizer()  # a test sets its own
        self.cloud: CloudCompleter | None = None  # left out, the app builds one
        self.clock = Clock()  # what every app built here tells its tickets the time by

    def prepare(self, settings: ApiSettings) -> None:
        """Stands in for `prepare_process`: records the call on the timeline."""
        self.events.append("prepare")
        self.prepared.append(settings)

    def make_data_dir(self, settings: AppSettings) -> Path:
        """Stands in for `ensure_data_dir`: records the call on the timeline, then makes the directory as the real one does."""
        self.events.append("data_dir")
        return ensure_data_dir(settings)

    def ready_token(self, data_dir: Path) -> str:
        """Stands in for `ensure_token`: records the call on the timeline, then reads the token file or makes it as the real one does."""
        self.events.append("token")
        return ensure_token(data_dir)

    def build_the_page(self) -> Path:
        """Put a build where the settings look for one: a page, its script, its own 404 page, and a file where each API route is.

        The files under `api/` and the `404.html` are decoys: an API route must
        answer where a file of its name is, and a missing path must be the
        envelope and never a page from the build.
        """
        self.build_dir.mkdir()
        (self.build_dir / "assets").mkdir()
        (self.build_dir / "api").mkdir()
        (self.build_dir / "index.html").write_text(PAGE)
        (self.build_dir / "404.html").write_text(BUILD_404)
        (self.build_dir / "assets" / "app.js").write_text(SCRIPT)
        (self.build_dir / "api" / "health").write_text(DECOY)
        (self.build_dir / "api" / "answers").write_text(DECOY)
        return self.build_dir

    def settings(self, **overrides) -> ApiSettings:
        """The api settings for this test's data directory, with `overrides` on top.

        The build directory sits under the data directory, where no build is
        until a test makes one, so no test serves a build that happens to be in
        the working directory.
        """
        values = {"data_dir": self.data_dir, "web_dist": self.build_dir}
        return ApiSettings(**(values | overrides))

    def build(self, settings: ApiSettings | None = None) -> FastAPI:
        """An app on `settings`, wired to this test's doubles, its ticket store reading this test's clock."""
        app = create_app(
            settings if settings is not None else self.settings(),
            open_graph=self.opener,
            engine=self.engine,
            check_ollama=self.ollama.check,
            cloud=self.cloud,
            recognizer=self.recognizer,
            synthesizer=self.synthesizer,
        )
        app.state.tickets.clock = self.clock
        return app

    @contextmanager
    def serving(
        self,
        settings: ApiSettings | None = None,
        *,
        app: FastAPI | None = None,
        without_token: bool = False,
    ) -> Iterator[TestClient]:
        """An app on `settings`, or the `app` given, started, and a client served by it until the block ends.

        The client carries the caller token by default, read from the token
        file once the app has started; `without_token` serves a caller that
        carries none.
        """
        with TestClient(
            app if app is not None else self.build(settings), base_url=BASE_URL
        ) as client:
            if not without_token:
                client.headers["Authorization"] = f"Bearer {read_token(self.data_dir)}"
            yield client


@pytest.fixture
def api(tmp_path, monkeypatch) -> Api:
    """One app under test.

    `prepare_process` is recorded and never run: its logging and its guard
    stay with a process for good, and the test run is not that process. The
    two steps the lifespan takes after it are recorded and run.
    """
    api = Api(tmp_path)
    monkeypatch.setattr(app_module, "prepare_process", api.prepare)
    monkeypatch.setattr(app_module, "ensure_data_dir", api.make_data_dir)
    monkeypatch.setattr(app_module, "ensure_token", api.ready_token)
    return api
