"""Tests for memory_of_you.guard, the process guard that keeps network use on loopback."""

import json
import os
import subprocess
import sys

import pytest

from memory_of_you.guard import host_is_allowed

OLLAMA_HOST = "ollama.lan"

# Run in a child interpreter: an audit hook cannot be removed, so the guard must
# never be installed in this process. Every scenario here is network-free once
# the guard is installed; the only address talked to is a loopback listener.
CHILD = """
import json
import socket

from memory_of_you.guard import GuardError, install_loopback_guard
from memory_of_you.settings import AppSettings

results = {
    "installed": install_loopback_guard(AppSettings()),
    "installed_again": install_loopback_guard(AppSettings()),
}


def attempt(name, operation):
    try:
        results[name] = {"returned": operation()}
    except GuardError as error:
        results[name] = {
            "refused": {"code": error.code, "message": error.message, "hint": error.hint}
        }
    except Exception as error:
        results[name] = {"unexpected": type(error).__name__}


def lookup_count(host):
    return len(socket.getaddrinfo(host, 80))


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
