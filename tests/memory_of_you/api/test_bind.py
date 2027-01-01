"""Tests for the premises `remote-access` stands on (the wildcard bind makes no name lookup, the guard, installed before the bind, would refuse one; and what reads an address, the door's `hostname()` and the test client included), and for the recipes `just serve` and `just link` as the justfile holds them."""

import asyncio
import asyncio.base_events
import ipaddress
import re
import socket
from pathlib import Path

import pytest

from memory_of_you.api.middleware import hostname
from memory_of_you.api.settings import SERVE_HOSTS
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


# ---- The recipes: what `just serve` admits, and `just link` ----
# Read as text, as `test_open_page.py` reads the justfile: no test runs a
# recipe, so the recipes themselves are the owner's walk.

ROOT = Path(__file__).resolve().parents[3]
# The first body line of `serve`: one line of the shell, as just runs each
# line of a recipe in a shell of its own.
THE_CASE = re.compile(
    r'    case "\{\{host\}\}" in (?P<alternatives>[^ )]+)\) ;; \*\) (?P<refusal>.+)'
)
THE_REFUSAL = (
    "echo \"just serve: '{{host}}' is not one of 127.0.0.1, localhost, ::1 "
    'and 0.0.0.0 (just open and just link need the server on loopback)." '
    ">&2; exit 1 ;; esac"
)
THE_UVICORN = (
    "    MOY_SERVE_HOST={{host}} uv run uvicorn memory_of_you.api.app:app "
    "--host {{host}} --port {{port}}"
)


def recipe_of(name: str) -> list[str]:
    """The lines of the justfile's recipe `name`, from its head to the line before the next recipe or comment."""
    lines = (ROOT / "justfile").read_text().splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(f"{name} "))
    end = start + 1
    while end < len(lines) and (lines[end].startswith(" ") or not lines[end]):
        end += 1
    return [line for line in lines[start:end] if line]


def the_case() -> re.Match:
    """The `serve` recipe's first body line, matched against `THE_CASE`; the recipe has a head and two lines, and nothing else."""
    head, case, uvicorn = recipe_of("serve")
    assert head == "serve host='127.0.0.1' port='8000':"
    assert uvicorn == THE_UVICORN
    matched = THE_CASE.fullmatch(case)
    assert matched is not None
    return matched


def test_just_serve_admits_exactly_the_serve_hosts_in_their_order():
    assert tuple(the_case()["alternatives"].split("|")) == SERVE_HOSTS


def test_just_serve_refuses_any_other_host_in_one_line_naming_the_same_hosts():
    refusal = the_case()["refusal"]

    assert refusal == THE_REFUSAL
    # The line the owner reads names the hosts the shell refuses, in order.
    listed = refusal.split(" is not one of ")[1].split(" (")[0]
    assert listed == ", ".join(SERVE_HOSTS[:-1]) + " and " + SERVE_HOSTS[-1]


def test_just_serve_hands_its_host_to_the_app_beside_telling_uvicorn():
    # Set on the uvicorn line itself: each line of a recipe runs in a shell
    # of its own, so a variable set on another line would not reach it.
    assert recipe_of("serve")[2] == THE_UVICORN
    assert THE_UVICORN.startswith("    MOY_SERVE_HOST={{host}} uv run uvicorn ")
    assert "--host {{host}} --port {{port}}" in THE_UVICORN


def test_just_link_runs_moy_open_with_the_address_and_the_port_and_nothing_else():
    assert recipe_of("link") == [
        "link address port='8000':",
        "    uv run moy-open --link {{address}} --port {{port}}",
    ]


@pytest.mark.parametrize("name", ["serve", "link"])
def test_each_recipe_has_a_comment_above_it(name):
    lines = (ROOT / "justfile").read_text().splitlines()
    head = next(i for i, line in enumerate(lines) if line.startswith(f"{name} "))

    assert lines[head - 1].startswith("# ")
