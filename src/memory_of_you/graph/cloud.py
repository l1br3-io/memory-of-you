"""The cloud completer: one opt-in request per question to an address the owner names, through Graphiti's generic client on the OpenAI SDK."""

import asyncio
import ipaddress
import logging
import re
import socket
from collections.abc import Awaitable, Callable, MutableMapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, NoReturn, Protocol

import openai

from memory_of_you.graph.cloud_key import KEY_FILE_NAME, KeyFileError, read_key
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


def build_http(transport=None) -> openai.DefaultAsyncHttpxClient:
    """Build the HTTP client of one cloud call: nothing taken from the environment, no redirect followed, the hook on.

    The transport, when one is given, replaces the network.
    """
    return openai.DefaultAsyncHttpxClient(
        trust_env=False,
        follow_redirects=False,
        event_hooks={"request": [_keep_allowed_headers]},
        transport=transport,
    )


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
