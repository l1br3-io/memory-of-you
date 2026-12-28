"""Tests for memory_of_you.guard, the process guard and the one call that readies a process."""

import asyncio
import ipaddress
import json
import logging
import os
import socket
import subprocess
import sys
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from memory_of_you.guard import (
    Admission,
    GuardError,
    _hook,
    admit,
    current_admission,
    host_is_allowed,
)

OLLAMA_HOST = "ollama.lan"

# Run in a child interpreter: an audit hook cannot be removed, so the guard must
# never be installed in this process. Every scenario here is network-free once
# the guard is installed; the only address talked to is a loopback listener.
ATTEMPT = """
def attempt(name, operation):
    try:
        results[name] = {"returned": operation()}
    except GuardError as error:
        results[name] = {
            "refused": {"code": error.code, "message": error.message, "hint": error.hint}
        }
    except Exception as error:
        results[name] = {"unexpected": type(error).__name__}
"""

ROUND_TRIP = """
def loopback_round_trip():
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = listener.getsockname()[1]
    client = socket.create_connection(("127.0.0.1", port), timeout=5)
    server, _ = listener.accept()
    server.sendall(b"pong")
    received = client.recv(5).decode()
    client.close()
    server.close()
    listener.close()
    return received
"""

CHILD = (
    """
import json
import socket

from memory_of_you.guard import GuardError, install_loopback_guard
from memory_of_you.settings import AppSettings

results = {
    "installed": install_loopback_guard(AppSettings()),
    "installed_again": install_loopback_guard(AppSettings()),
}
"""
    + ATTEMPT
    + ROUND_TRIP
    + """

def lookup_count(host):
    return len(socket.getaddrinfo(host, 80))


def unix_connect():
    return socket.socket(socket.AF_UNIX).connect("__SOCKET_PATH__")


socket.setdefaulttimeout(5)
attempt("connect_non_loopback", lambda: socket.socket().connect(("192.0.2.1", 9)))
attempt("loopback_round_trip", loopback_round_trip)
attempt("getaddrinfo_non_loopback", lambda: lookup_count("192.0.2.1"))
attempt("gethostbyname_non_loopback", lambda: socket.gethostbyname("192.0.2.1"))
attempt("gethostbyaddr_non_loopback", lambda: socket.gethostbyaddr("192.0.2.1"))
attempt("getnameinfo_non_loopback", lambda: socket.getnameinfo(("192.0.2.1", 80), 0))
attempt("getaddrinfo_ollama_host", lambda: lookup_count("192.0.2.9"))
attempt("getaddrinfo_localhost", lambda: lookup_count("localhost"))
attempt("sendto_non_loopback", lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b"x", ("192.0.2.1", 9)))
attempt("unix_connect", unix_connect)
print(json.dumps(results))
"""
)

# prepare_process installs the guard too. Graphiti switches its telemetry off
# under pytest, so the child hides pytest to run the branch the shell variable
# controls; nothing here builds a Graphiti, so nothing is ever sent.
PREPARE_CHILD = (
    """
import json
import logging
import os
import socket
import sys

sys.modules.pop("pytest", None)

from graphiti_core.telemetry.telemetry import is_telemetry_enabled

from memory_of_you.guard import GuardError, prepare_process
from memory_of_you.logging_setup import HANDLER_NAME
from memory_of_you.settings import AppSettings

results = {
    "pytest_imported": "pytest" in sys.modules,
    "telemetry_before": is_telemetry_enabled(),
}
added_hooks = []
add_audit_hook = sys.addaudithook


def counting_audit_hook(hook):
    added_hooks.append(hook)
    add_audit_hook(hook)


def state():
    root = logging.getLogger()
    return {
        "handlers": [handler.name for handler in root.handlers].count(HANDLER_NAME),
        "level": root.level,
        "hooks": len(added_hooks),
        "telemetry": is_telemetry_enabled(),
        "variable": os.environ["GRAPHITI_TELEMETRY_ENABLED"],
    }


sys.addaudithook = counting_audit_hook
settings = AppSettings()
prepare_process(settings)
results["first"] = state()
prepare_process(settings)
results["second"] = state()
"""
    + ATTEMPT
    + ROUND_TRIP
    + """
socket.setdefaulttimeout(5)
attempt("connect_non_loopback", lambda: socket.socket().connect(("192.0.2.1", 9)))
results["loopback_round_trip"] = loopback_round_trip()
print(json.dumps(results))
"""
)


@pytest.fixture(scope="module")
def guarded(tmp_path_factory):
    """The scenarios' results from one guarded child process."""
    socket_path = tmp_path_factory.mktemp("guard") / "none.sock"
    completed = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            CHILD.replace("__SOCKET_PATH__", str(socket_path)),
        ],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "MOY_OLLAMA_URL": "http://192.0.2.9:11434"},
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)


@pytest.fixture(scope="module")
def prepared():
    """The results of one child process that readied itself with telemetry on in its shell."""
    completed = subprocess.run(
        [sys.executable, "-I", "-c", PREPARE_CHILD],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "GRAPHITI_TELEMETRY_ENABLED": "true"},
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)


@pytest.mark.parametrize(
    "host",
    [
        None,
        "",
        "localhost",
        "LOCALHOST",
        "127.0.0.1",
        "127.9.9.9",
        "::1",
        "::ffff:127.0.0.1",
    ],
)
def test_no_host_loopback_and_the_ollama_host_are_allowed(host):
    assert host_is_allowed(host, OLLAMA_HOST)


@pytest.mark.parametrize(
    "host", ["192.0.2.1", "0.0.0.0", "::", "example.com", "ollama.lan.evil.com", "lan"]
)
def test_every_other_host_is_refused(host):
    assert not host_is_allowed(host, OLLAMA_HOST)


def test_the_ollama_host_match_ignores_case():
    assert host_is_allowed("OLLAMA.LAN", OLLAMA_HOST)


def test_connecting_to_a_non_loopback_address_is_refused(guarded):
    assert guarded["connect_non_loopback"]["refused"]["code"] == "NON_LOOPBACK_REFUSED"


def test_a_loopback_connection_succeeds(guarded):
    assert guarded["loopback_round_trip"] == {"returned": "pong"}


@pytest.mark.parametrize(
    "scenario",
    [
        "getaddrinfo_non_loopback",
        "gethostbyname_non_loopback",
        "gethostbyaddr_non_loopback",
        "getnameinfo_non_loopback",
    ],
)
def test_a_name_lookup_for_another_host_is_refused(guarded, scenario):
    assert guarded[scenario]["refused"]["code"] == "NON_LOOPBACK_REFUSED"


def test_a_datagram_to_another_host_is_refused(guarded):
    assert guarded["sendto_non_loopback"]["refused"]["code"] == "NON_LOOPBACK_REFUSED"


def test_the_host_of_ollama_url_is_allowed(guarded):
    assert guarded["getaddrinfo_ollama_host"]["returned"] > 0


def test_localhost_is_allowed(guarded):
    assert guarded["getaddrinfo_localhost"]["returned"] > 0


def test_a_unix_socket_is_not_refused(guarded):
    assert guarded["unix_connect"] == {"unexpected": "FileNotFoundError"}


def test_the_message_names_the_operation_and_the_host_class_only(guarded):
    connect = guarded["connect_non_loopback"]["refused"]["message"]
    lookup = guarded["getaddrinfo_non_loopback"]["refused"]["message"]
    datagram = guarded["sendto_non_loopback"]["refused"]["message"]

    for message, operation in [
        (connect, "connection"),
        (lookup, "name lookup"),
        (datagram, "datagram send"),
    ]:
        assert operation in message
        assert "loopback" in message
        assert "192.0.2" not in message


def test_a_second_install_adds_no_guard(guarded):
    assert guarded["installed"] is True
    assert guarded["installed_again"] is False


def test_graphiti_telemetry_stays_off_even_when_the_shell_says_true(prepared):
    # Read on the live branch: pytest is out of sys.modules and the variable said true.
    assert prepared["pytest_imported"] is False
    assert prepared["telemetry_before"] is True

    assert prepared["first"]["variable"] == "false"
    assert prepared["first"]["telemetry"] is False
    assert prepared["second"]["telemetry"] is False


def test_prepare_process_sets_up_logging_and_installs_the_guard(prepared):
    assert prepared["first"]["handlers"] == 1
    assert prepared["first"]["level"] == logging.INFO
    assert prepared["first"]["hooks"] == 1

    assert prepared["connect_non_loopback"]["refused"]["code"] == "NON_LOOPBACK_REFUSED"
    assert prepared["loopback_round_trip"] == "pong"


def test_a_second_prepare_process_adds_no_handler_and_no_guard(prepared):
    assert prepared["second"]["handlers"] == 1
    assert prepared["second"]["hooks"] == 1


# The guard's one door (cloud-llm): what an admission lets through, called on
# the hook as a function. Made-up arguments, so no socket is made and no
# lookup is sent, and the guard is still never installed in this process.
CLOUD_HOST = "cloud.example"
PINNED = "192.0.2.9"
PINNED_V6 = "2606:4700::6810:84e5"
NEXT_TO_PINNED = "192.0.2.10"


@contextmanager
def admitted(*addresses: str):
    """An admission of the cloud host with the addresses pinned, as the completer opens it."""
    with admit(CLOUD_HOST) as pin:
        pin(addresses)
        yield


def lookup_of(host: str) -> tuple[str, tuple, str]:
    return ("socket.getaddrinfo", (host, 443, 0, socket.SOCK_STREAM, 6), OLLAMA_HOST)


def connect_to(address: str) -> tuple[str, tuple, str]:
    sock = SimpleNamespace(family=socket.AF_INET)
    return ("socket.connect", (sock, (address, 443)), OLLAMA_HOST)


def test_with_an_admission_the_hosts_name_and_a_pinned_address_pass_and_nothing_else():
    with admitted(PINNED, PINNED_V6):
        admission = current_admission()
        assert host_is_allowed(CLOUD_HOST, OLLAMA_HOST, admission)
        assert host_is_allowed("Cloud.Example", OLLAMA_HOST, admission)
        assert host_is_allowed(PINNED, OLLAMA_HOST, admission)
        assert host_is_allowed(PINNED_V6, OLLAMA_HOST, admission)
        # An address next to a pinned one, and another name.
        assert not host_is_allowed(NEXT_TO_PINNED, OLLAMA_HOST, admission)
        assert not host_is_allowed("other.example", OLLAMA_HOST, admission)
        # As before.
        for host in [None, "", "localhost", "127.0.0.1", "::1", OLLAMA_HOST]:
            assert host_is_allowed(host, OLLAMA_HOST, admission), host
        # The admission left out: the door is not open to the caller who omits it.
        assert not host_is_allowed(CLOUD_HOST, OLLAMA_HOST)
        assert not host_is_allowed(PINNED, OLLAMA_HOST)

    # Outside the block the guard is what it was.
    assert not host_is_allowed(CLOUD_HOST, OLLAMA_HOST)
    assert not host_is_allowed(PINNED, OLLAMA_HOST)
    assert current_admission() is None


def test_the_hook_lets_through_the_admitted_name_and_the_pinned_addresses_only():
    with pytest.raises(GuardError):
        _hook(*lookup_of(CLOUD_HOST))
    with pytest.raises(GuardError):
        _hook(*connect_to(PINNED))

    with admit(CLOUD_HOST):
        _hook(*lookup_of(CLOUD_HOST))
        # Pinned in the block, so empty until then.
        with pytest.raises(GuardError):
            _hook(*connect_to(PINNED))
    assert current_admission() is None

    with admitted(PINNED):
        _hook(*lookup_of(CLOUD_HOST))
        _hook(*lookup_of("CLOUD.EXAMPLE"))
        _hook(*connect_to(PINNED))
        _hook(*lookup_of("localhost"))
        _hook(*lookup_of(OLLAMA_HOST))
        _hook(*connect_to("127.0.0.1"))
        for made_up in [
            connect_to(NEXT_TO_PINNED),
            connect_to(PINNED_V6),
            lookup_of("other.example"),
            lookup_of("cloud.example.evil.com"),
        ]:
            with pytest.raises(GuardError) as refused:
                _hook(*made_up)
            assert refused.value.code == "NON_LOOPBACK_REFUSED"
    assert current_admission() is None

    with pytest.raises(GuardError):
        _hook(*lookup_of(CLOUD_HOST))
    with pytest.raises(GuardError):
        _hook(*connect_to(PINNED))


def open_a_block(host: str) -> None:
    """Open an admission of `host` and leave it at once."""
    with admit(host):
        pass


def test_two_admissions_at_once_are_refused_and_the_first_stays_open():
    with pytest.raises(RuntimeError), admit(CLOUD_HOST):
        open_a_block(CLOUD_HOST)
    assert current_admission() is None

    def another_is_refused() -> Admission | None:
        with pytest.raises(RuntimeError):
            open_a_block("other.example")
        return current_admission()

    with admit(CLOUD_HOST):
        assert another_is_refused() == Admission(CLOUD_HOST, frozenset())
    assert current_admission() is None


def test_the_admission_closes_on_a_return_an_exception_and_a_cancellation():
    def returns_from_the_block() -> str:
        with admit(CLOUD_HOST):
            return "returned"

    assert returns_from_the_block() == "returned"
    assert current_admission() is None

    def raises_from_the_block() -> None:
        with admit(CLOUD_HOST):
            raise ValueError("inside the block")

    with pytest.raises(ValueError, match="inside the block"):
        raises_from_the_block()
    assert current_admission() is None

    async def cancelled_while_open() -> None:
        entered = asyncio.Event()

        async def hangs() -> None:
            with admit(CLOUD_HOST):
                entered.set()
                await asyncio.sleep(10)

        task = asyncio.create_task(hangs())
        await entered.wait()
        assert current_admission() == Admission(CLOUD_HOST, frozenset())
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(cancelled_while_open())
    assert current_admission() is None


def test_addresses_are_pinned_as_addresses_and_not_as_text():
    with admit("Cloud.Example") as pin:
        # A scope id is dropped, a mapped address is the address it maps to,
        # and what does not parse pins nothing.
        pin([f"{PINNED}%eth0", "not-an-address", PINNED_V6, "::ffff:192.0.2.10"])
        pin(["fe80::1%eth0"])
        admission = current_admission()
        assert admission.host == CLOUD_HOST
        assert admission.addresses == frozenset(
            ipaddress.ip_address(text)
            for text in [PINNED, PINNED_V6, NEXT_TO_PINNED, "fe80::1"]
        )
        assert host_is_allowed("fe80::1", OLLAMA_HOST, admission)
        assert host_is_allowed("fe80::1%wlan0", OLLAMA_HOST, admission)
        assert host_is_allowed("::ffff:192.0.2.10", OLLAMA_HOST, admission)
        assert not host_is_allowed("fe80::2", OLLAMA_HOST, admission)
    assert current_admission() is None

    # The block has ended: what it yielded pins nothing any more.
    with pytest.raises(RuntimeError):
        pin([PINNED])
    assert current_admission() is None
