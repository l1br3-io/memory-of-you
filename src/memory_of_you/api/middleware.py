"""The middleware that makes a localhost API safe to run next to every other page in the browser: the host check, the body limit, the security headers and the request log."""

import logging
import time
from urllib.parse import quote

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from memory_of_you.api.errors import (
    INVALID_HOST_MESSAGE,
    PAYLOAD_TOO_LARGE_MESSAGE,
    error_response,
)

LOGGER = logging.getLogger(__name__)

SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (
        b"content-security-policy",
        (
            b"default-src 'self'; script-src 'self'; style-src 'self'; "
            b"img-src 'self' data:; connect-src 'self'; base-uri 'self'; "
            b"form-action 'self'; frame-ancestors 'none'"
        ),
    ),
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"strict-origin-when-cross-origin"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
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


def refused_at_the_door(
    scope: Scope, allowed_hosts: frozenset[str], max_body_bytes: int
) -> JSONResponse | None:
    """The refusal a request gets before any part of the app runs; None for one that goes in.

    A foreign `Host` is refused first, whatever the body. Then a body that
    declares more bytes than allowed, which is never read.
    """
    if hostname(scope) not in allowed_hosts:
        return error_response(400, "INVALID_HOST", INVALID_HOST_MESSAGE)
    declared = body_size_declared(scope)
    if declared is not None and declared > max_body_bytes:
        return error_response(413, "PAYLOAD_TOO_LARGE", PAYLOAD_TOO_LARGE_MESSAGE)
    return None


class Hardening:
    """The outermost layer of the app.

    No request reaches the router under a foreign `Host`, because any page
    the browser has open could otherwise send one to 127.0.0.1, nor with a
    body that declares more bytes than allowed. No response leaves without
    the security headers, and every request is one log line.

    The declared size is refused here and not by FastAPI's `max_body_size` on
    the app: that limit answers from outside this layer, with a plain-text
    413 that has neither the envelope nor the security headers.
    """

    def __init__(
        self, app: ASGIApp, allowed_hosts: tuple[str, ...], max_body_bytes: int
    ) -> None:
        self.app = app
        self.allowed_hosts = frozenset(host.lower() for host in allowed_hosts)
        self.max_body_bytes = max_body_bytes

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
                scope, self.allowed_hosts, self.max_body_bytes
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
