"""Tests for the premises `remote-access` stands on: the wildcard bind makes no name lookup (the guard, installed before the bind, would refuse one), and what reads an address, the door's `hostname()` and the test client included."""

import asyncio
import asyncio.base_events
import ipaddress
import socket

import pytest

from memory_of_you.api.middleware import hostname
from memory_of_you.guard import host_is_allowed
from tests.memory_of_you.api.conftest import envelope
from tests.memory_of_you.test_guard import OLLAMA_HOST

PORT = 8000
THE_WILDCARD = "0.0.0.0"

# ---- Premise 1: the wildcard bind makes no name lookup ----

RESOLVED = [
    ("0.0.0.0", "the wildcard"),
    ("127.0.0.1", "the loopback address"),
    ("::1", "the IPv6 loopback address"),
    ("192.168.1.20", "an address of a network"),
]


@pytest.mark.parametrize(
    "host", [row[0] for row in RESOLVED], ids=[row[1] for row in RESOLVED]
)
def test_an_address_is_resolved_without_a_socket_and_without_a_lookup(
    host, monkeypatch
):
    def no_socket(*args, **kwargs):
        raise AssertionError("a socket was opened")

    monkeypatch.setattr(socket, "socket", no_socket)

    # The arguments `create_server` gives it, through `_create_server_getaddrinfo`.
    info = asyncio.base_events._ipaddr_info(
        host, PORT, socket.AF_UNSPEC, socket.SOCK_STREAM, 0
    )

    assert isinstance(info, tuple)


def test_the_wildcard_is_resolved_as_the_ipv4_wildcard_on_the_port():
    family, kind, proto, _, address = asyncio.base_events._ipaddr_info(
        THE_WILDCARD, PORT, socket.AF_UNSPEC, socket.SOCK_STREAM, 0
    )

    assert family == socket.AF_INET
    assert kind == socket.SOCK_STREAM
    assert proto == socket.IPPROTO_TCP
    assert address == (THE_WILDCARD, PORT)


def test_a_name_is_not_resolved_and_so_is_looked_up():
    assert (
        asyncio.base_events._ipaddr_info(
            "localhost", PORT, socket.AF_UNSPEC, socket.SOCK_STREAM, 0
        )
        is None
    )


class LoopStandIn:
    """What `create_server` asks to resolve a host: the two methods of the real loop that do it, and a `getaddrinfo` that refuses as the guard would."""

    _create_server_getaddrinfo = (
        asyncio.base_events.BaseEventLoop._create_server_getaddrinfo
    )
    _ensure_resolved = asyncio.base_events.BaseEventLoop._ensure_resolved

    def __init__(self) -> None:
        self.looked_up: list[str] = []

    async def getaddrinfo(self, host, port, **options):
        self.looked_up.append(host)
        raise LookupError("a name lookup was made")


@pytest.mark.parametrize(
    "host, looked_up",
    [(THE_WILDCARD, []), ("localhost", ["localhost"])],
    ids=["the wildcard", "a name"],
)
def test_binding_the_wildcard_never_reaches_the_lookup_a_name_does(host, looked_up):
    loop = LoopStandIn()

    async def bind() -> None:
        infos = await loop._create_server_getaddrinfo(
            host, PORT, socket.AF_UNSPEC, socket.AI_PASSIVE
        )
        assert isinstance(infos, list) and infos

    if looked_up:
        with pytest.raises(LookupError):
            asyncio.run(bind())
    else:
        asyncio.run(bind())

    assert loop.looked_up == looked_up


# ---- Premise 2: the guard would refuse the wildcard, so premise 1 has to hold ----


def test_the_guard_refuses_the_wildcard_and_lets_the_loopback_address_through():
    assert host_is_allowed(THE_WILDCARD, OLLAMA_HOST) is False
    assert host_is_allowed("127.0.0.1", OLLAMA_HOST) is True


# ---- Premise 3: what reads as an address ----

ADDRESSES = [
    ("192.168.1.20", "an IPv4 address"),
    ("FD00::1", "an IPv6 address, in upper case"),
    ("::ffff:192.168.1.20", "an IPv4 address mapped in IPv6"),
    ("fe80::1%eth0", "a link-local address with its scope"),
    ("0.0.0.0", "the wildcard"),
]
NOT_ADDRESSES = [
    ("localhost", "a name"),
    ("", "the empty string"),
    ("192.168.001.020", "an IPv4 address with leading zeros"),
    ("0x7f.1", "an IPv4 address in hexadecimal"),
    ("2130706433", "an IPv4 address as one number"),
    ("192.168.1.20.", "an IPv4 address with a trailing dot"),
    ("1.2.3", "three numbers"),
    ("192.168.1.20.evil.com", "an address as a prefix of a name"),
]


@pytest.mark.parametrize(
    "text", [row[0] for row in ADDRESSES], ids=[row[1] for row in ADDRESSES]
)
def test_the_address_library_reads_an_address(text):
    assert ipaddress.ip_address(text) is not None


@pytest.mark.parametrize(
    "text", [row[0] for row in NOT_ADDRESSES], ids=[row[1] for row in NOT_ADDRESSES]
)
def test_the_address_library_refuses_what_is_not_one(text):
    with pytest.raises(ValueError):
        ipaddress.ip_address(text)


# ---- Premise 4: what the door's hostname() makes of an address ----


@pytest.mark.parametrize(
    "header, expected",
    [
        ("192.168.1.20:8000", "192.168.1.20"),
        ("[fd00::1]:8000", "fd00::1"),
        ("[::1", ""),
    ],
    ids=[
        "an address and a port",
        "an IPv6 address in brackets",
        "a bracket never closed",
    ],
)
def test_what_the_door_reads_off_an_address_host(header, expected):
    scope = {"headers": [(b"host", header.encode("latin-1"))]}

    assert hostname(scope) == expected


# ---- Premise 5: the test client sends an address Host as it is given ----


def test_the_test_client_sends_an_address_host_as_given_and_the_default_door_refuses_it(
    api,
):
    with api.serving() as client:
        local = client.get("/api/health")
        by_address = client.get("/api/health", headers={"host": "192.168.1.20:8000"})

    assert local.status_code == 200
    assert by_address.status_code == 400
    assert envelope(by_address)["code"] == "INVALID_HOST"
