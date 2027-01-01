"""The middleware that makes a localhost API safe to run next to every other page in the browser: the host check, the caller token at the door, the body limit, the security headers and the request log."""

import ipaddress
import logging
import time
from typing import Protocol
from urllib.parse import quote

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from memory_of_you.api.errors import (
    INVALID_HOST_MESSAGE,
    PAYLOAD_TOO_LARGE_MESSAGE,
    UNAUTHORIZED_MESSAGE,
    error_response,
)
from memory_of_you.api.token import credentials_in, is_the_token

LOGGER = logging.getLogger(__name__)

API = "/api"
# The one address under `/api` that needs no token, and for POST alone.
TOKEN_PATH = "/api/token"
# The one address whose body may be larger than the rest: the WAV the page
# heard, cut by its own limit at the door as everywhere else.
TRANSCRIPTIONS_PATH = "/api/transcriptions"
# The two challenges of the door's 401: of a request that carried nothing the
# door could use, and of one whose credentials are not the token.
CHALLENGE = "Bearer"
CHALLENGE_INVALID = 'Bearer error="invalid_token"'

SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (
        b"content-security-policy",
        (
            b"default-src 'self'; script-src 'self'; style-src 'self'; "
            b"img-src 'self' data:; media-src 'self' blob:; "
            b"connect-src 'self'; base-uri 'self'; form-action 'self'; "
            b"frame-ancestors 'none'"
        ),
    ),
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"strict-origin-when-cross-origin"),
    (b"permissions-policy", b"camera=(), microphone=(self), geolocation=()"),
)


def hostname(scope: Scope) -> str:
    """The hostname of the request's `Host` header: the port removed, the bracket form of an IPv6 address unwrapped, in lower case."""
    for name, value in scope["headers"]:
        if name == b"host":
            host = value.decode("latin-1")
            break
    else:
        return ""
    if host.startswith("["):
        end = host.find("]")
        return host[1:end].lower() if end != -1 else ""
    return host.rsplit(":", 1)[0].lower()


def is_address(host: str) -> bool:
    """Whether `host` is an address literal, as `ipaddress.ip_address` reads one: IPv4 or IPv6, mapped, with a scope, or the wildcard. A name that mimics an address is not one."""
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def host_admitted(host: str, allowed_hosts: frozenset[str], any_address: bool) -> bool:
    """Whether a request under `host` may go in: the host is listed, or the bind is the wildcard and the host is an address. The empty host never goes in.

    DNS rebinding sends a name, so on every bind a name goes in only when it
    is listed; under the wildcard bind an address goes in because the owner's
    devices reach the machine by one, and no list can know them all.
    """
    if not host:
        return False
    return host in allowed_hosts or (any_address and is_address(host))


def body_size_declared(scope: Scope) -> int | None:
    """How many bytes the request's `Content-Length` says the body holds; None without the header, or with one that is not a plain count."""
    for name, value in scope["headers"]:
        if name == b"content-length":
            if not value.isdigit():
                return None
            try:
                return int(value)
            except ValueError:  # more digits than int() reads
                return None
    return None


def asks_for_the_token(scope: Scope) -> bool:
    """Whether the request's path is `/api` or under `/api/`, a known route or not; only exactly `POST /api/token` is left open.

    The path is the decoded one, the same the router routes on, so
    `/api/%68ealth` is asked for the token like `/api/health`.
    """
    path = scope["path"]
    if not (path == API or path.startswith(f"{API}/")):
        return False
    return not (path == TOKEN_PATH and scope["method"] == "POST")


def refused_without_the_token(scope: Scope, token: str | None) -> JSONResponse | None:
    """The 401 of a request under `/api` that carries no valid caller token, with the challenge that says whether it carried nothing the door could use, or credentials that are not the token; None for a request not under `/api`, or for one that carries it.

    The answer comes off the headers alone, the same for every path, so the
    body of a refused request is never opened.
    """
    if not asks_for_the_token(scope):
        return None
    carried = [value for name, value in scope["headers"] if name == b"authorization"]
    credentials = credentials_in(carried)
    if is_the_token(credentials, token):
        return None
    challenge = CHALLENGE if credentials is None else CHALLENGE_INVALID
    return error_response(
        401, "UNAUTHORIZED", UNAUTHORIZED_MESSAGE, {"WWW-Authenticate": challenge}
    )


def refused_at_the_door(
    scope: Scope,
    allowed_hosts: frozenset[str],
    max_body_bytes: int,
    token: str | None,
    any_address: bool = False,
) -> JSONResponse | None:
    """The refusal a request gets before any part of the app runs; None for one that goes in.

    A foreign `Host` is refused first, whatever the body: one that is neither
    listed nor, under the wildcard bind, an address (`host_admitted`). Then a
    request under `/api` that carries no valid caller token, whose body is
    never read. Then a body that declares more bytes than allowed, which is
    never read either.
    """
    if not host_admitted(hostname(scope), allowed_hosts, any_address):
        return error_response(400, "INVALID_HOST", INVALID_HOST_MESSAGE)
    unopened = refused_without_the_token(scope, token)
    if unopened is not None:
        return unopened
    declared = body_size_declared(scope)
    if declared is not None and declared > max_body_bytes:
        return error_response(413, "PAYLOAD_TOO_LARGE", PAYLOAD_TOO_LARGE_MESSAGE)
    return None


class TokenHolder(Protocol):
    """What holds the caller token while the app runs; the lifespan fills it at start-up, and it is None until then."""

    token: str | None


class Hardening:
    """The outermost layer of the app.

    No request reaches the router under a foreign `Host`, because any page
    the browser has open could otherwise send one to 127.0.0.1, nor under
    `/api` without the caller token, nor with a body that declares more bytes
    than allowed. No response leaves without the security headers, and every
    request is one log line.

    The token is read off `holder` at each request, so it is the one the last
    start-up read; until there is one, every request under `/api` is refused.

    Under the wildcard bind (`any_address`, set once at start-up from the
    settings) the door also admits a `Host` that is an address, since the
    owner's devices reach the machine by one; a name goes in only when it is
    listed, on every bind.

    The declared size is refused here and not by FastAPI's `max_body_size` on
    the app: that limit answers from outside this layer, with a plain-text
    413 that has neither the envelope nor the security headers.
    """

    def __init__(
        self,
        app: ASGIApp,
        allowed_hosts: tuple[str, ...],
        max_body_bytes: int,
        holder: TokenHolder,
        *,
        any_address: bool = False,
        path_limits: dict[str, int] | None = None,
    ) -> None:
        self.app = app
        self.allowed_hosts = frozenset(host.lower() for host in allowed_hosts)
        self.max_body_bytes = max_body_bytes
        self.holder = holder
        self.any_address = any_address
        self.path_limits = dict(path_limits or {})

    def limit_of(self, path: str) -> int:
        """The limit the door compares a declared size with: the path's own, when it was built with one for it, and the one limit everywhere else.

        The path is matched whole: a slash on it is another path, and keeps
        the limit of every other one.
        """
        return self.path_limits.get(path, self.max_body_bytes)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = time.perf_counter()
        status: int | None = None

        async def send_hardened(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message = {
                    **message,
                    "headers": [*message.get("headers", []), *SECURITY_HEADERS],
                }
            await send(message)

        try:
            refused = refused_at_the_door(
                scope,
                self.allowed_hosts,
                self.limit_of(scope["path"]),
                self.holder.token,
                self.any_address,
            )
            if refused is None:
                await self.app(scope, receive, send_hardened)
            else:
                await refused(scope, receive, send_hardened)
        finally:
            # The method and the path without its query: never a header value,
            # never a body. The path is written percent-encoded, as it arrived:
            # the server hands it over decoded, and a `%0A` in it would else
            # end the line and start one of the app's own.
            LOGGER.info(
                "api.request method=%s path=%s status=%s seconds=%.3f",
                scope["method"],
                quote(scope["path"], safe="/"),
                status,
                time.perf_counter() - started,
            )
