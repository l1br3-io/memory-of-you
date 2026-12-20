"""The middleware that makes a localhost API safe to run next to every other page in the browser: the host check, the security headers and the request log."""

import logging
import time

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from memory_of_you.api.errors import INVALID_HOST_MESSAGE, error_response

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


class Hardening:
    """The outermost layer of the app.

    No request reaches the router under a foreign `Host`, because any page
    the browser has open could otherwise send one to 127.0.0.1. No response
    leaves without the security headers, and every request is one log line.
    """

    def __init__(self, app: ASGIApp, allowed_hosts: tuple[str, ...]) -> None:
        self.app = app
        self.allowed_hosts = frozenset(host.lower() for host in allowed_hosts)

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
            if hostname(scope) in self.allowed_hosts:
                await self.app(scope, receive, send_hardened)
            else:
                refused = error_response(400, "INVALID_HOST", INVALID_HOST_MESSAGE)
                await refused(scope, receive, send_hardened)
        finally:
            # The method and the path without its query: never a header value, never a body.
            LOGGER.info(
                "api.request method=%s path=%s status=%s seconds=%.3f",
                scope["method"],
                scope["path"],
                status,
                time.perf_counter() - started,
            )
