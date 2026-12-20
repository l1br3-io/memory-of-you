"""The process guard: once installed, no connection or name lookup leaves loopback or the Ollama host."""

import ipaddress
import os
import socket
import sys
from collections.abc import Callable
from functools import partial
from typing import Any
from urllib.parse import urlsplit

from memory_of_you.errors import MoyError
from memory_of_you.logging_setup import setup_logging
from memory_of_you.settings import AppSettings

LOOPBACK_NAME = "localhost"
# Graphiti reads this variable in graphiti_core/telemetry/telemetry.py and
# sends usage events to PostHog unless it says otherwise.
TELEMETRY_VARIABLE = "GRAPHITI_TELEMETRY_ENABLED"

# The audit events the guard acts on, each named by the operation the owner reads.
# The names are rows of the audit events table in the Python docs.
_OPERATION_OF = {
    "socket.connect": "connection",
    "socket.sendto": "datagram send",
    "socket.sendmsg": "datagram send",
    "socket.getaddrinfo": "name lookup",
    "socket.gethostbyname": "name lookup",
    "socket.gethostbyaddr": "name lookup",
    "socket.getnameinfo": "name lookup",
}
_TO_AN_ADDRESS = ("socket.connect", "socket.sendto", "socket.sendmsg")

_installed = False


class GuardError(MoyError):
    """The process guard refused a connection or a name lookup that would leave the machine."""


def host_is_allowed(host: str | None, ollama_host: str) -> bool:
    """Return whether the guard lets a host through: no host at all, loopback, or the Ollama host."""
    if host is None or host == "":
        return True
    host = host.lower()
    if host == LOOPBACK_NAME or host == ollama_host:
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    if address.version == 6 and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return address.is_loopback


def _host_of(event: str, args: tuple[Any, ...]) -> str | bytes | None:
    """Return the host an audited socket operation names."""
    if event in _TO_AN_ADDRESS:
        sock, address = args
        if sock.family == socket.AF_UNIX:
            return None
        return address[0]
    if event == "socket.getnameinfo":
        return args[0][0]
    return args[0]


def _refuses(event: str, args: tuple[Any, ...], ollama_host: str) -> bool:
    if event not in _OPERATION_OF:
        return False
    try:
        raw = _host_of(event, args)
    except (AttributeError, IndexError, TypeError, ValueError):
        # An argument of a shape the guard cannot read names no host it may trust.
        return True
    host = raw.decode("ascii", errors="replace") if isinstance(raw, bytes) else raw
    return not host_is_allowed(host, ollama_host)


def _hook(event: str, args: tuple[Any, ...], ollama_host: str) -> None:
    if _refuses(event, args, ollama_host):
        raise GuardError(
            "NON_LOOPBACK_REFUSED",
            f"Refused a {_OPERATION_OF[event]}: the host is neither loopback nor the Ollama host.",
            "Nothing may leave this machine. If Ollama runs on another computer, point MOY_OLLAMA_URL at it.",
        )


def install_loopback_guard(settings: AppSettings) -> bool:
    """Refuse, for the rest of the process, every connection and name lookup that is not loopback or the Ollama host.

    An installed guard cannot be removed; returns False when one is already installed.
    """
    global _installed
    if _installed:
        return False
    ollama_host = (urlsplit(settings.ollama_url).hostname or "").lower()
    hook: Callable[[str, tuple[Any, ...]], None] = partial(
        _hook, ollama_host=ollama_host
    )
    sys.addaudithook(hook)
    _installed = True
    return True


def prepare_process(settings: AppSettings) -> None:
    """Ready a process for one entry point: logging, Graphiti's telemetry off, then the guard.

    A second call is harmless: it adds no handler and no guard.
    """
    setup_logging(settings)
    os.environ[TELEMETRY_VARIABLE] = "false"
    install_loopback_guard(settings)
