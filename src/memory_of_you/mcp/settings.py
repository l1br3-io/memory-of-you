"""The mcp settings: the address of the running server, which must be on this machine, and the one timeout of a question."""

import ipaddress
from urllib.parse import urlsplit

from pydantic import Field, field_validator

from memory_of_you.settings import AppSettings

SERVER_URL_SENTENCE = (
    "MOY_MCP_SERVER_URL must be an http address on this machine, "
    "like http://127.0.0.1:8000."
)
TIMEOUT_SENTENCE = "MOY_MCP_REQUEST_TIMEOUT_SECONDS must be above zero."


class McpSettings(AppSettings):
    """What `moy-mcp` reads from the environment, beside the process-wide settings: the server's address, and one timeout for a question.

    Each field's variable is its alias, so it is read without the process-wide
    prefix: `MOY_MCP_SERVER_URL`, not `MOY_SERVER_URL`.
    """

    server_url: str = Field(
        default="http://127.0.0.1:8000", validation_alias="MOY_MCP_SERVER_URL"
    )
    request_timeout_seconds: float = Field(
        default=150.0, validation_alias="MOY_MCP_REQUEST_TIMEOUT_SECONDS"
    )

    @field_validator("server_url", mode="before")
    @classmethod
    def _on_this_machine(cls, value: object) -> str:
        if not is_server_address(value):
            raise ValueError(SERVER_URL_SENTENCE)
        return value

    @field_validator("request_timeout_seconds", mode="before")
    @classmethod
    def _above_zero(cls, value: object) -> float:
        try:
            seconds = float(value)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            seconds = -1.0
        # `not seconds > 0` and not `seconds <= 0`: NaN is above nothing.
        if not seconds > 0:
            raise ValueError(TIMEOUT_SENTENCE)
        return seconds


def is_server_address(value: object) -> bool:
    """Whether `value` is an `http://` address on this machine: the host is `localhost` or a loopback literal, with a port or without one, with no path but `/`, and with no query, no fragment and no user information."""
    if not isinstance(value, str) or any(_is_blank(char) for char in value):
        return False
    try:
        parts = urlsplit(value)
        scheme, host, port = parts.scheme, parts.hostname, parts.port
        has_user_information = parts.username is not None
        bare_path = parts.path in ("", "/")
    except ValueError:
        # A port that is no number or out of range, or a bracket IPv6 cannot close.
        return False
    return (
        scheme == "http"
        and is_loopback_host(host)
        and not has_user_information
        and bare_path
        and "?" not in value
        and "#" not in value
        and (port is None or 0 <= port <= 65535)
    )


def is_loopback_host(host: str | None) -> bool:
    """Whether `host` is `localhost` or a literal loopback address, by the rule the process guard connects by."""
    if host is None:
        return False
    if host == "localhost":
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    if address.version == 6 and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return address.is_loopback


def _is_blank(char: str) -> bool:
    return char.isspace() or ord(char) < 0x20 or ord(char) == 0x7F
