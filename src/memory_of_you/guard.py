"""The process guard: once installed, no connection or name lookup leaves loopback or the Ollama host, except through one admission open for one call."""

import ipaddress
import os
import socket
import sys
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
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


@dataclass(frozen=True, slots=True)
class Admission:
    """The guard's one door while it is open: a host's name, and the addresses pinned for it."""

    host: str  # lower-case
    addresses: frozenset[
        ipaddress.IPv4Address | ipaddress.IPv6Address
    ]  # empty until pinned


class _OpenAdmission:
    """The block that holds the door open; its `Admission` is what the rest of the process reads."""

    def __init__(self, host: str) -> None:
        self.admission = Admission(host, frozenset())


# The admission that is open, if one is.
_open: _OpenAdmission | None = None


def current_admission() -> Admission | None:
    """Return the admission that is open, or None when the guard has its door shut."""
    return None if _open is None else _open.admission


def _address_of(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """The address a host names, or None when it names none.

    Read as an address and not as text: a scope id after `%` is dropped, and
    an address mapped in IPv6 is the address it maps to.
    """
    try:
        address = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return None
    if address.version == 6 and address.ipv4_mapped is not None:
        return address.ipv4_mapped
    return address


def host_is_allowed(
    host: str | None, ollama_host: str, admission: Admission | None = None
) -> bool:
    """Return whether the guard lets a host through: no host at all, loopback, the Ollama host, or the host and a pinned address of one admission."""
    if host is None or host == "":
        return True
    host = host.lower()
    if host == LOOPBACK_NAME or host == ollama_host:
        return True
    if admission is not None and host == admission.host:
        return True
    address = _address_of(host)
    if address is None:
        return False
    if address.is_loopback:
        return True
    return admission is not None and address in admission.addresses


def _pinned(
    addresses: Iterable[str],
) -> frozenset[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    """The addresses a list of texts names; what does not parse pins nothing."""
    return frozenset(
        address for address in map(_address_of, addresses) if address is not None
    )


@contextmanager
def admit(host: str) -> Iterator[Callable[[Iterable[str]], None]]:
    """Open the guard's one door for one block, and yield the callable that pins addresses in it.

    Inside the block the guard lets through the name lookups of `host` and
    connections to the addresses pinned in it, and nothing else. A second
    admission while one is open raises `RuntimeError`. The admission closes
    when the block ends, by return, by exception or by cancellation.
    """
    global _open
    if _open is not None:
        raise RuntimeError(
            "An admission is already open: one host at a time, for one call."
        )
    open_admission = _OpenAdmission(host.lower())
    _open = open_admission

    def pin(addresses: Iterable[str]) -> None:
        if _open is not open_admission:
            raise RuntimeError(
                "The admission has closed: addresses are pinned inside its block alone."
            )
        held = open_admission.admission
        open_admission.admission = Admission(
            held.host, held.addresses | _pinned(addresses)
        )

    try:
        yield pin
    finally:
        _open = None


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
    return not host_is_allowed(host, ollama_host, current_admission())


def _hook(event: str, args: tuple[Any, ...], ollama_host: str) -> None:
    if _refuses(event, args, ollama_host):
        raise GuardError(
            "NON_LOOPBACK_REFUSED",
            f"Refused a {_OPERATION_OF[event]}: the host is neither loopback nor the Ollama host.",
            "Nothing may leave this machine. If Ollama runs on another computer, point MOY_OLLAMA_URL at it.",
        )


def install_loopback_guard(settings: AppSettings) -> bool:
    """Refuse, for the rest of the process, every connection and name lookup that is not loopback, the Ollama host, or inside one admission.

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
