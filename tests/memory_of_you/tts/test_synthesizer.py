"""The premises the worker's design stands on, each pinned before any line of the module is written: what a child is given, where its streams go, what ends it, and what ends a read that waits.

The child here is `fake_worker.py`, a script of the tests, started by hand
with `subprocess.Popen`. Nothing of the synthesizer exists yet; these tests
are its ground.
"""

import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

FAKE_WORKER = Path(__file__).parent / "fake_worker.py"
PROC = Path("/proc")


def start_worker(
    *arguments: str, child_fd: int, pass_fds: tuple[int, ...]
) -> subprocess.Popen:
    """The fake worker, started by hand: its three standard streams at DEVNULL, `pass_fds` holding what the test says."""
    return subprocess.Popen(
        [sys.executable, str(FAKE_WORKER), *arguments, str(child_fd)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        pass_fds=pass_fds,
    )


def read_line(peer: socket.socket) -> dict:
    """One JSON line off the test's end of the socket, or a failure after ten seconds."""
    peer.settimeout(10)
    line = peer.makefile("rb").readline()
    assert line != b""
    return json.loads(line)


def configure(peer: socket.socket) -> None:
    """Send the configuration line the worker reads first, as the server will."""
    peer.settimeout(10)
    peer.sendall(
        b'{"model": "m", "tokens": "t", "lexicon": "l", "rule_fsts": "",'
        b' "speaker": 0, "threads": 4}\n'
    )


def stop(process: subprocess.Popen) -> None:
    process.kill()
    process.wait(timeout=10)


# ---- Premise 1: what the child is given ----


def test_the_child_sees_the_socket_and_not_a_descriptor_the_parent_kept():
    parent, child = socket.socketpair()
    # A descriptor the test holds open, out of `pass_fds`: a number the child
    # is told of and is not given.
    stray = os.open("/dev/null", os.O_RDONLY)
    process = None
    try:
        process = start_worker(
            "--mode",
            "inherit",
            "--stray",
            str(stray),
            child_fd=child.fileno(),
            pass_fds=(child.fileno(),),
        )
        configure(parent)
        reply = read_line(parent)
        assert reply["ready"] is True
        assert reply["socket"] is True
        assert reply["stray"] is False
    finally:
        if process is not None:
            stop(process)
        parent.close()
        child.close()
        os.close(stray)


@pytest.mark.skipif(not PROC.exists(), reason="/proc is absent here")
def test_between_ready_and_the_first_request_the_child_holds_the_stream_descriptors_and_the_socket_alone():
    parent, child = socket.socketpair()
    process = None
    try:
        process = start_worker(
            "--mode", "answer", child_fd=child.fileno(), pass_fds=(child.fileno(),)
        )
        configure(parent)
        assert read_line(parent)["ready"] is True
        held = sorted(int(name) for name in os.listdir(PROC / str(process.pid) / "fd"))
        assert held == sorted([0, 1, 2, child.fileno()])
    finally:
        if process is not None:
            stop(process)
        parent.close()
        child.close()


@pytest.mark.skipif(not PROC.exists(), reason="/proc is absent here")
def test_the_childs_three_standard_streams_are_devnull():
    parent, child = socket.socketpair()
    process = None
    try:
        process = start_worker(
            "--mode", "answer", child_fd=child.fileno(), pass_fds=(child.fileno(),)
        )
        configure(parent)
        assert read_line(parent)["ready"] is True
        for fd in (0, 1, 2):
            link = os.readlink(str(PROC / str(process.pid) / "fd" / str(fd)))
            assert link == "/dev/null"
    finally:
        if process is not None:
            stop(process)
        parent.close()
        child.close()


# ---- Premise 3: the child ends alone ----


def test_a_child_that_exits_itself_ends_with_its_own_status_and_the_test_goes_on():
    parent, child = socket.socketpair()
    process = None
    try:
        process = start_worker(
            "--mode", "exit", child_fd=child.fileno(), pass_fds=(child.fileno(),)
        )
        assert process.wait(timeout=10) == 7
    finally:
        parent.close()
        child.close()


# ---- Premise 4: the child ends at the socket's end ----


def test_a_child_whose_parent_closes_the_socket_ends_by_itself_at_status_zero(tmp_path):
    journal = tmp_path / "journal"
    parent, child = socket.socketpair()
    process = None
    try:
        process = start_worker(
            "--mode",
            "answer",
            "--journal",
            str(journal),
            child_fd=child.fileno(),
            pass_fds=(child.fileno(),),
        )
        configure(parent)
        assert read_line(parent)["ready"] is True
        parent.close()
        assert process.wait(timeout=10) == 0
        assert journal.read_text().strip().splitlines()[-1] == "eof"
    finally:
        if process is not None and process.poll() is None:
            stop(process)
        child.close()


# ---- Premise 5: a read that waits ends ----


def test_a_read_without_a_timeout_returns_the_empty_bytes_once_the_worker_is_killed():
    parent, child = socket.socketpair()
    process = None
    try:
        process = start_worker(
            "--mode",
            "hang",
            "--hang-at",
            "request",
            child_fd=child.fileno(),
            pass_fds=(child.fileno(),),
        )
        # The test's own copy of the child's end goes now, as the server's
        # will: an end of file then names the worker alone.
        child.close()
        configure(parent)
        assert read_line(parent)["ready"] is True
        parent.settimeout(None)
        parent.sendall(b'{"id": 1, "text": "one"}\n')

        what_the_read_gave: list[bytes] = []

        def blocked_read() -> None:
            what_the_read_gave.append(parent.recv(4096))

        reader = threading.Thread(target=blocked_read)
        reader.start()
        time.sleep(0.2)  # the read is in `recv` before the worker is killed
        assert reader.is_alive()
        process.kill()
        process.wait(timeout=10)
        reader.join(timeout=10)
        assert not reader.is_alive()
        assert what_the_read_gave == [b""]
    finally:
        if process is not None and process.poll() is None:
            stop(process)
        parent.close()
        child.close()


def test_a_read_under_a_half_second_timeout_raises_timeouterror_at_about_half_a_second():
    parent, child = socket.socketpair()
    process = None
    try:
        process = start_worker(
            "--mode",
            "hang",
            "--hang-at",
            "request",
            child_fd=child.fileno(),
            pass_fds=(child.fileno(),),
        )
        configure(parent)
        assert read_line(parent)["ready"] is True
        parent.settimeout(0.5)
        parent.sendall(b'{"id": 1, "text": "one"}\n')
        started = time.perf_counter()
        with pytest.raises(TimeoutError):
            parent.recv(4096)
        elapsed = time.perf_counter() - started
        assert 0.3 < elapsed < 2.0
    finally:
        if process is not None and process.poll() is None:
            stop(process)
        parent.close()
        child.close()
