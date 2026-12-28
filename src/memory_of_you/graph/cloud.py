"""The cloud completer: one opt-in request per question to an address the owner names, through Graphiti's generic client on the OpenAI SDK."""

from collections.abc import MutableMapping
from typing import Protocol

import openai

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
