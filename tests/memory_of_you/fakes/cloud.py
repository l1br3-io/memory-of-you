"""Fakes for the cloud's tests: a transport that answers as told or not at all, a name lookup that records, a completer ready on them and a fake one that records what it was asked. No test resolves a name or sends a packet."""

import asyncio
import json
from collections.abc import Callable, Sequence
from pathlib import Path

import httpx2
from pydantic import BaseModel

from memory_of_you.graph.cloud import (
    CloudCompleter,
    CloudHealth,
    CloudSettings,
)
from memory_of_you.graph.cloud_key import key_file, read_key
from memory_of_you.guard import current_admission
from tests.memory_of_you.fakes.graph import Completion

# An address no request is ever sent to: the transport answers, nothing else.
HOST = "cloud.example"
BASE_URL = f"https://{HOST}/v1"
MODEL = "cloud-model"
# Sentinels: each must appear only where its test says it may.
KEY = "MARKER-key-9c2e"
LOCAL_MODEL = "MARKER-local-model-7f3a"
PROVIDER = "MARKER-provider-body-2c8f"
QUESTION = "Who was at the door? MARKER-question-6b1e"
MESSAGES = [("system", "You answer from the messages given."), ("user", QUESTION)]
PINNED = "192.0.2.9"
# The two settings that make the cloud ready; the key file makes it the third.
READY = {"cloud_llm_base_url": BASE_URL, "cloud_llm_model": MODEL}


class Draft(BaseModel):
    answer: str


class FakeResolve:
    """Stands in for the module's own name lookup and records what it was asked."""

    def __init__(
        self,
        addresses: frozenset[str] = frozenset({PINNED}),
        fails_with: Exception | None = None,
    ) -> None:
        self.addresses = addresses
        self.fails_with = fails_with
        self.calls: list[tuple[str, int]] = []

    async def __call__(self, host: str, port: int) -> frozenset[str]:
        self.calls.append((host, port))
        if self.fails_with is not None:
            raise self.fails_with
        return self.addresses


class Answering:
    """An `httpx2.MockTransport` that keeps each request and answers as told.

    A 200 carries `content` as the reply; any other status carries a body with
    the provider's sentinel in it, and `headers` too; `fail` is raised instead
    of an answer. The admission open while the request was made is kept with
    the request.
    """

    def __init__(
        self,
        status: int = 200,
        content: str = '{"answer": "fine"}',
        fail: Exception | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.requests: list[httpx2.Request] = []
        self.admissions: list[object] = []
        self.status = status
        self.content = content
        self.fail = fail
        self.headers = headers
        self.transport = httpx2.MockTransport(self._answer)

    def _answer(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        self.admissions.append(current_admission())
        if self.fail is not None:
            raise self.fail
        if self.status == 200:
            body = {"choices": [{"message": {"content": self.content}}]}
        else:
            body = {"error": {"message": f"{PROVIDER} the provider's own words"}}
        return httpx2.Response(self.status, json=body, headers=self.headers)

    def body(self, index: int = 0) -> dict:
        return json.loads(self.requests[index].content)


class Hanging:
    """A provider that does not answer in time, on an `httpx2.MockTransport`.

    That transport enforces no timeout, so the handler does what a real
    transport would: it waits the request's own read timeout and then raises
    the error a real one raises. With `forever` it never answers at all, for a
    call that something else ends. `arrived` is set once a request has reached
    the provider.
    """

    def __init__(self, *, forever: bool = False) -> None:
        self.forever = forever
        self.arrived = asyncio.Event()
        self.requests: list[httpx2.Request] = []
        self.transport = httpx2.MockTransport(self._hang)

    async def _hang(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        self.arrived.set()
        if self.forever:
            await asyncio.Event().wait()
        await asyncio.sleep(request.extensions["timeout"]["read"])
        raise httpx2.ReadTimeout(
            "The provider did not answer in time.", request=request
        )


def make_key(data_dir: Path, content: str = KEY) -> Path:
    """The key file as the owner makes it: written once, by hand, for the owner alone."""
    data_dir.mkdir(parents=True, exist_ok=True)
    path = key_file(data_dir)
    path.write_text(content, encoding="ascii")
    path.chmod(0o600)
    return path


def completer(
    data_dir: Path,
    *,
    answering: Answering | None = None,
    transport: httpx2.AsyncBaseTransport | None = None,
    lookup: FakeResolve | None = None,
    read: Callable[[Path], str] = read_key,
    **settings,
) -> tuple[CloudCompleter, Answering, FakeResolve]:
    """A completer on a transport that answers, a name lookup that answers and the key reader given.

    `transport` replaces the answering one, for a provider that hangs.
    """
    answering = answering or Answering()
    lookup = lookup or FakeResolve()
    built = CloudCompleter(
        CloudSettings(data_dir=data_dir, **settings),
        read_key=read,
        resolve=lookup,
        transport=transport or answering.transport,
    )
    return built, answering, lookup


class FakeCompleter:
    """Stands in for the cloud completer and records what it was asked: the state, and each completion.

    `health` is the state it reports, READY by default; `replies` are given
    back in turn, an exception raised, a model returned; asked for more than
    it holds, it fails the test.
    """

    def __init__(
        self,
        replies: Sequence[BaseModel | Exception] = (),
        health: CloudHealth | None = None,
    ) -> None:
        self.health = health or CloudHealth("READY", MODEL, HOST, ())
        self.states = 0
        self.completions: list[Completion] = []
        self.replies: list[BaseModel | Exception] = list(replies)

    def state(self) -> CloudHealth:
        self.states += 1
        return self.health

    async def complete_json(
        self,
        messages: Sequence[tuple[str, str]],
        response_model: type[BaseModel],
        *,
        model: str | None = None,
        max_tokens: int = 1024,
    ) -> BaseModel:
        self.completions.append(
            Completion(tuple(messages), response_model, model, max_tokens)
        )
        if not self.replies:
            raise AssertionError(
                "The fake completer was asked for a reply it was not given."
            )
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


async def ask(
    built: CloudCompleter,
    messages: Sequence[tuple[str, str]] = MESSAGES,
    response_model: type[BaseModel] = Draft,
):
    """Ask as the engine does: the local model's name handed over, to be left there."""
    return await built.complete_json(
        messages, response_model, model=LOCAL_MODEL, max_tokens=77
    )
