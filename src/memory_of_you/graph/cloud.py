"""The cloud completer: one opt-in request per question to an address the owner names, through Graphiti's generic client on the OpenAI SDK."""

import asyncio
import ipaddress
import logging
import re
import socket
import time
from collections.abc import Awaitable, Callable, MutableMapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, NoReturn, Protocol

import openai
from graphiti_core.llm_client.config import DEFAULT_MAX_TOKENS, ModelSize
from graphiti_core.llm_client.openai_generic_client import OpenAIGenericClient
from graphiti_core.prompts.models import Message
from openai import AsyncOpenAI
from pydantic import BaseModel

from memory_of_you.graph.cloud_key import KEY_FILE_NAME, KeyFileError, read_key
from memory_of_you.graph.wrapper import (
    EpisodeInput,
    EpisodeRecord,
    Fact,
    Graph,
    GraphError,
    GraphHealth,
    Retrieved,
)
from memory_of_you.guard import GuardError, admit
from memory_of_you.settings import AppSettings

LOGGER = logging.getLogger(__name__)

# Below the engine's answer_timeout_seconds of 120, so that a provider which
# hangs is the cloud's own failure and never the engine's timeout.
CLOUD_TIMEOUT_SECONDS = 100.0

# The only headers a request may carry. Which of them appear is the transport's business.
ALLOWED_HEADERS = frozenset(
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


class _Request(Protocol):
    """What the hook needs of a request: its headers, which it may rewrite."""

    @property
    def headers(self) -> MutableMapping[str, str]: ...


async def _keep_allowed_headers(request: _Request) -> None:
    """Drop every header the allowlist does not name, before the request leaves."""
    for name in [
        name for name in request.headers if name.lower() not in ALLOWED_HEADERS
    ]:
        del request.headers[name]


class SecondRequest(Exception):
    """The hook of one cloud call refused a second request: one call is one request."""


class _RequestGate:
    """The request hook of one cloud call: the allowed headers alone, the key as the one credential, and one request alone.

    The key is written into the `Authorization` header here, last before the
    request leaves. The SDK merges the headers of `OPENAI_CUSTOM_HEADERS`
    after its own, so a credential in the shell would otherwise go to the
    provider in place of the key. A second request is refused before it is
    sent, and the gate remembers, so that the call ends as `CLOUD_FAILED` and
    not as a failure to connect.
    """

    def __init__(self, key: str) -> None:
        self._bearer = f"Bearer {key}"
        self.requests = 0  # those let through
        self.refused = False

    async def __call__(self, request: _Request) -> None:
        if self.requests >= 1:
            self.refused = True
            raise SecondRequest
        self.requests += 1
        await _keep_allowed_headers(request)
        request.headers["Authorization"] = self._bearer


def build_http(
    transport=None, *, hook: Callable[[_Request], Awaitable[None]] | None = None
) -> openai.DefaultAsyncHttpxClient:
    """Build the HTTP client of one cloud call: nothing taken from the environment, no redirect followed, the hook on.

    The transport, when one is given, replaces the network. The hook, when one
    is given, replaces the one that keeps the allowed headers alone.
    """
    return openai.DefaultAsyncHttpxClient(
        trust_env=False,
        follow_redirects=False,
        event_hooks={"request": [hook or _keep_allowed_headers]},
        transport=transport,
    )


# ---- The one call ----

CLOUD_MESSAGES = {
    "CLOUD_NOT_CONFIGURED": "The cloud model is not set up. The server log says what is missing.",
    "CLOUD_KEY_REFUSED": "The cloud model did not accept the key.",
    "CLOUD_BUSY": "The cloud model is busy. Try again in a moment.",
    "CLOUD_BAD_REQUEST": "The cloud model did not take the request. Its settings may not fit it; the server log says the status.",
    "CLOUD_UNREACHABLE": "The cloud model could not be reached.",
    "CLOUD_FAILED": "The cloud model could not answer. The server log says why.",
}


class CloudError(GraphError):
    """A cloud call failed. `code` is one of the six, `cause` an exception's class name or `none`, `status` the provider's or None."""

    def __init__(
        self, code: str, cause: str = "none", status: int | None = None, hint: str = ""
    ) -> None:
        super().__init__(code, CLOUD_MESSAGES[code], cause, hint)
        self.status = status


class OneAttemptClient(OpenAIGenericClient):
    """Graphiti's generic client with its retry wrapper replaced by one attempt: the body it builds is Graphiti's, the second ask is nobody's."""

    async def _generate_response_with_retry(
        self,
        messages: list[Message],
        response_model: type[BaseModel] | None = None,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        model_size: ModelSize = ModelSize.medium,
        *,
        model: str | None,
    ) -> dict:
        return await self._generate_response(
            messages, response_model, max_tokens, model_size, model=model
        )


def _root_cause(error: BaseException) -> str:
    """The class name of the exception at the end of the chain of causes; never a text."""
    current = error
    for _ in range(8):
        if current.__cause__ is None:
            break
        current = current.__cause__
    return type(current).__name__


def _status_of(error: BaseException) -> int | None:
    """The provider's HTTP status behind an exception, or None; a number, never a text.

    Graphiti raises its own error for a 429, with the SDK's as its cause.
    """
    for candidate in (error, error.__cause__):
        if isinstance(candidate, openai.APIStatusError):
            return candidate.status_code
    return None


def _code_for(error: BaseException, status: int | None) -> str:
    """The code for what happened: the status when the provider answered, the exception's class when none did."""
    if status is not None:
        if status in (401, 403):
            return "CLOUD_KEY_REFUSED"
        if status == 429:
            return "CLOUD_BUSY"
        if 400 <= status < 500:
            return "CLOUD_BAD_REQUEST"
        return "CLOUD_FAILED"
    unreachable = (
        openai.APIConnectionError,
        openai.APITimeoutError,
        GuardError,
        OSError,
    )
    return "CLOUD_UNREACHABLE" if isinstance(error, unreachable) else "CLOUD_FAILED"


# ---- Ready or not ----

# The base URL's rule as one pattern: `https://`, or `http://` on loopback (read
# after the match); a host of letters, digits, dots and hyphens, or one IPv6
# address in brackets; a port optional; a path optional, of unreserved
# characters; no user information, no query, no fragment.
_BASE_URL = re.compile(
    r"(?P<scheme>https?)://"
    r"(?P<host>\[[0-9a-f:.]+\]|[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?)"
    r"(?::(?P<port>[0-9]{1,5}))?"
    r"(?P<path>(?:/[a-z0-9._~-]+)*/?)?",
    re.IGNORECASE,
)


class CloudSettings(AppSettings):
    """The process-wide settings with the cloud's three; given to none of them, the cloud is off."""

    cloud_llm_base_url: str | None = None  # MOY_CLOUD_LLM_BASE_URL
    cloud_llm_model: str | None = None  # MOY_CLOUD_LLM_MODEL
    cloud_llm_output: Literal["json_schema", "json_object"] = "json_schema"


CloudState = Literal["OFF", "NOT_READY", "READY"]


@dataclass(frozen=True, slots=True)
class CloudHealth:
    """Whether the cloud can be asked now: its state, and what is missing when it cannot."""

    state: CloudState
    model: str | None  # None unless the model is set
    host: str | None  # the base URL's host: never its path, never the key
    missing: tuple[str, ...]  # some of ("base_url", "model", "key"), in that order


def _breaks_the_rule() -> NoReturn:
    raise ValueError("The base URL breaks its rule.")


def _is_loopback(host: str) -> bool:
    """Whether the host is loopback as it is written; no name is looked up."""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def split_base_url(url: str) -> tuple[str, int, str]:
    """Split a base URL into its host, its port and the base a request is built on.

    The host is lower-case, without brackets and without the port. The base is
    the URL without a trailing slash, the host in lower case, a port only when
    one is given. `ValueError` when the value breaks the rule.
    """
    matched = _BASE_URL.fullmatch(url)
    if matched is None:
        _breaks_the_rule()
    scheme = matched["scheme"].lower()
    port = matched["port"]
    path = matched["path"].rstrip("/")
    if any(segment in {".", ".."} for segment in path.split("/")):
        _breaks_the_rule()
    if matched["host"].startswith("["):
        host = str(ipaddress.IPv6Address(matched["host"][1:-1]))
    else:
        host = matched["host"].lower()
    if scheme == "http" and not _is_loopback(host):
        _breaks_the_rule()
    base = f"{scheme}://[{host}]" if ":" in host else f"{scheme}://{host}"
    if port is None:
        number = 443 if scheme == "https" else 80
    else:
        number = int(port)
        if not 1 <= number <= 65535:
            _breaks_the_rule()
        base += f":{number}"
    return host, number, base + path


async def resolve(host: str, port: int) -> frozenset[str]:
    """Look the host up for the port, off the event loop; `OSError` when the system cannot."""
    infos = await asyncio.to_thread(
        socket.getaddrinfo, host, port, 0, socket.SOCK_STREAM
    )
    return frozenset(info[4][0] for info in infos)


class CloudCompleter:
    """The cloud's side of one question: whether it can be asked, and the one call when it can."""

    def __init__(
        self,
        settings: CloudSettings,
        *,
        read_key: Callable[[Path], str] = read_key,
        resolve: Callable[[str, int], Awaitable[frozenset[str]]] = resolve,
        transport=None,  # replaces the network in tests
    ) -> None:
        self.settings = settings
        self._read_key = read_key
        self._resolve = resolve
        self._transport = transport

    def _settings_now(self) -> tuple[str | None, tuple[str, int, str] | None]:
        """The model's name and the address as (host, port, base), each None when not given or breaking its rule."""
        model = (self.settings.cloud_llm_model or "").strip() or None
        url = self.settings.cloud_llm_base_url
        if url is None:
            return model, None
        try:
            return model, split_base_url(url)
        except ValueError:
            return model, None

    def state(self) -> CloudHealth:
        """Return whether the cloud can be asked; never raises, resolves no name and sends nothing."""
        url = self.settings.cloud_llm_base_url
        model = (self.settings.cloud_llm_model or "").strip() or None
        if url is None and model is None:
            return CloudHealth("OFF", None, None, ())
        missing: list[str] = []
        host = None
        if url is None:
            missing.append("base_url")
        else:
            try:
                host, _, _ = split_base_url(url)
            except ValueError:
                missing.append("base_url")
        if model is None:
            missing.append("model")
        try:
            self._read_key(self.settings.data_dir)
        except KeyFileError:
            missing.append("key")
        except Exception as error:  # noqa: BLE001
            # A failure no rule foresaw: named by its class, and still no raise.
            LOGGER.warning(
                "cloud.key_file=%s read_failed=%s", KEY_FILE_NAME, type(error).__name__
            )
            missing.append("key")
        if missing:
            return CloudHealth("NOT_READY", model, host, tuple(missing))
        return CloudHealth("READY", model, host, ())

    def _key_or_failure(self) -> str:
        """Read the key for one call; a `CloudError` when it cannot be had."""
        try:
            return self._read_key(self.settings.data_dir)
        except KeyFileError as error:
            code = (
                "CLOUD_NOT_CONFIGURED"
                if error.rule == "absent"
                else "CLOUD_KEY_REFUSED"
            )
            failure = CloudError(code, type(error).__name__)
        except Exception as error:  # noqa: BLE001
            # A failure no rule foresaw is still a failure of the key, by its class.
            failure = CloudError("CLOUD_FAILED", type(error).__name__)
        # Raised outside the except blocks: nothing of the reader's exception
        # is chained to ours.
        raise failure

    async def complete_json(
        self,
        messages: Sequence[tuple[str, str]],
        response_model: type[BaseModel],
        *,
        model: str | None = None,
        max_tokens: int = 1024,
    ) -> BaseModel:
        """Ask the cloud for one JSON object, by one request, and return it checked against the model.

        `model` is the engine's, the local answer model's name: it is left
        here and never sent. A failure raises `CloudError`, built in this
        module from a status or an exception's class, never from a text.
        """
        del model
        started = time.monotonic()
        gate: _RequestGate | None = None
        try:
            key, cloud_model, address = self._ready_for_a_call()
            gate = _RequestGate(key)
            reply = await self._ask(
                key, cloud_model, address, gate, messages, response_model, max_tokens
            )
        except CloudError as error:
            shown = "none" if error.status is None else error.status
            LOGGER.warning(
                "cloud.call failed requests=%d code=%s status=%s cause=%s seconds=%.1f",
                0 if gate is None else gate.requests,
                error.code,
                shown,
                error.cause,
                time.monotonic() - started,
            )
            raise
        LOGGER.info(
            "cloud.call ok requests=%d seconds=%.1f",
            gate.requests,
            time.monotonic() - started,
        )
        return reply

    def _ready_for_a_call(self) -> tuple[str, str, tuple[str, int, str]]:
        """The key, the model's name and the address for one call, read again now; a `CloudError` when the cloud cannot be asked."""
        model, address = self._settings_now()
        if model is None or address is None:
            raise CloudError("CLOUD_NOT_CONFIGURED")
        return self._key_or_failure(), model, address

    async def _ask(
        self,
        key: str,
        cloud_model: str,
        address: tuple[str, int, str],
        gate: _RequestGate,
        messages: Sequence[tuple[str, str]],
        response_model: type[BaseModel],
        max_tokens: int,
    ) -> BaseModel:
        """Make the one request inside the admission, and return the reply checked against the model."""
        host, port, base = address
        http = build_http(self._transport, hook=gate)
        try:
            with admit(host) as pin:
                pin(await self._resolve(host, port))
                client = AsyncOpenAI(
                    api_key=key,
                    base_url=base,
                    timeout=CLOUD_TIMEOUT_SECONDS,
                    max_retries=0,
                    http_client=http,
                )
                try:
                    reply = await OneAttemptClient(
                        client=client,
                        structured_output_mode=self.settings.cloud_llm_output,
                    ).generate_response(
                        [
                            Message(role=role, content=content)
                            for role, content in messages
                        ],
                        response_model=response_model,
                        max_tokens=max_tokens,
                        model=cloud_model,
                    )
                    return response_model.model_validate(reply)
                finally:
                    await client.close()
        except Exception as error:  # noqa: BLE001
            # Built here and raised below, outside the except block: the
            # library's exception, whose text can hold the provider's, is not
            # chained to ours.
            if gate.refused:
                failure = CloudError("CLOUD_FAILED", SecondRequest.__name__)
            else:
                failure = CloudError(
                    _code_for(error, _status_of(error)),
                    _root_cause(error),
                    _status_of(error),
                )
        raise failure


class GraphWithCloud:
    """The graph the engine is given for a cloud question: the completion goes to the cloud, every other call to the graph it wraps.

    Search and reads never leave this machine, and the reply is judged by the
    engine's own checks against the evidence, as a local reply is.
    """

    def __init__(self, graph: Graph, cloud: CloudCompleter) -> None:
        self._graph = graph
        self._cloud = cloud

    async def add_episode(self, episode: EpisodeInput) -> EpisodeRecord:
        return await self._graph.add_episode(episode)

    async def get_episodes(self, uuids: Sequence[str]) -> list[EpisodeRecord]:
        return await self._graph.get_episodes(uuids)

    async def search_episodes(self, query: str) -> list[EpisodeRecord]:
        return await self._graph.search_episodes(query)

    async def search_facts(self, query: str) -> tuple[Fact, ...]:
        return await self._graph.search_facts(query)

    async def search(self, query: str) -> Retrieved:
        return await self._graph.search(query)

    async def complete_json(
        self,
        messages: Sequence[tuple[str, str]],
        response_model: type[BaseModel],
        *,
        model: str | None = None,
        max_tokens: int = 1024,
    ) -> BaseModel:
        return await self._cloud.complete_json(
            messages, response_model, model=model, max_tokens=max_tokens
        )

    async def health(self) -> GraphHealth:
        return await self._graph.health()

    async def close(self) -> None:
        await self._graph.close()
