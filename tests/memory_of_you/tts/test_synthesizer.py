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


# ---- The synthesizer, on the fake worker ----
#
# The engine is real and the worker's process is its own, so the tests give
# the synthesizer a `command` that starts `fake_worker.py`: a child that
# speaks the protocol and does what a line of its own arguments tells it.
# What a real voice sounds like is the owner's note, never a row.

import asyncio
import logging
import struct
import subprocess
from typing import ClassVar

from memory_of_you.tts.settings import TtsHealth, TtsSettings
from memory_of_you.tts.synthesizer import Synthesizer, TtsError

# The synthesizer's own logger, by its name: a record's name is a string.
THE_SYNTHESIZER = "memory_of_you.tts.synthesizer"
from memory_of_you.tts.wav import wrap_pcm16

FRAMES_OF_THE_FAKE = struct.pack("<4h", 0, 100, -100, 200)
SENTINEL = "kulapoo-the-word-the-lexicon-lacks"

READY_HEALTH = TtsHealth(state="READY", missing=())


def a_file(tmp_path, name):
    path = tmp_path / name
    path.write_bytes(b"")
    return path


def ready_settings(tmp_path, **overrides):
    values = {
        "tts_model": a_file(tmp_path, "lessac.onnx"),
        "tts_tokens": a_file(tmp_path, "tokens.txt"),
        "tts_lexicon": a_file(tmp_path, "lexicon.txt"),
    }
    return TtsSettings(**(values | overrides))


def a_command(mode="answer", journal=None, *extra):
    def command(fd):
        arguments = [sys.executable, str(FAKE_WORKER), "--mode", mode]
        if journal is not None:
            arguments += ["--journal", str(journal)]
        return tuple(arguments + list(extra) + [str(fd)])

    return command


def the_warnings(caplog):
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == THE_SYNTHESIZER and record.levelno == logging.WARNING
    ]


# ---- state: what health says, read from the settings alone ----


def test_with_no_setting_the_reading_is_off_and_all_three_parts_are_missing():
    health = Synthesizer(TtsSettings()).state()

    assert health.state == "OFF"
    assert health.missing == ("model", "tokens", "lexicon")


def test_a_part_missing_or_not_a_regular_file_is_not_ready_with_the_lacking_named(
    tmp_path,
):
    settings = ready_settings(tmp_path).model_copy(update={"tts_model": None})
    missing_model = Synthesizer(settings).state()
    assert missing_model.state == "NOT_READY"
    assert missing_model.missing == ("model",)

    directory = tmp_path / "a directory"
    directory.mkdir()
    settings = ready_settings(tmp_path).model_copy(update={"tts_lexicon": directory})
    not_a_file = Synthesizer(settings).state()
    assert not_a_file.state == "NOT_READY"
    assert not_a_file.missing == ("lexicon",)


def test_with_the_three_files_it_is_ready_and_starts_nothing(tmp_path):
    started = []

    def command(fd):
        started.append(fd)
        raise AssertionError("state() started a worker")

    settings = ready_settings(tmp_path)

    assert Synthesizer(settings, command=command).state() == READY_HEALTH
    assert started == []


# ---- synthesize: the worker started at the first request and kept ----


def test_a_request_starts_the_worker_and_answers_the_fake_frames_as_wav(tmp_path):
    journal = tmp_path / "journal"
    synthesizer = Synthesizer(
        ready_settings(tmp_path, tts_timeout_seconds=10),
        command=a_command(journal=journal),
    )

    audio = asyncio.run(synthesizer.synthesize(SENTINEL))

    assert audio == wrap_pcm16(FRAMES_OF_THE_FAKE, 22050)
    assert synthesizer.state().state == "READY"
    assert journal.read_text().strip().splitlines() == [
        "start",
        "config",
        "ready",
        "request 1",
        "reply 1",
    ]
    asyncio.run(synthesizer.close())


def test_two_requests_at_once_are_both_answered_one_after_the_other(tmp_path):
    journal = tmp_path / "journal"
    synthesizer = Synthesizer(
        ready_settings(tmp_path, tts_timeout_seconds=10),
        command=a_command(journal=journal),
    )

    async def both():
        return await asyncio.gather(
            synthesizer.synthesize("the first"),
            synthesizer.synthesize("the second"),
        )

    first, second = asyncio.run(both())
    assert first == second == wrap_pcm16(FRAMES_OF_THE_FAKE, 22050)
    lines = journal.read_text().strip().splitlines()
    assert (
        lines.index("request 1")
        < lines.index("reply 1")
        < lines.index("request 2")
        < lines.index("reply 2")
    )
    asyncio.run(synthesizer.close())


def test_one_arriving_while_a_worker_starts_waits_for_it(tmp_path):
    synthesizer = Synthesizer(
        ready_settings(tmp_path, tts_timeout_seconds=10),
        command=a_command("answer", None, "--start-delay", "0.5"),
    )
    order = []

    async def numbered(number):
        audio = await synthesizer.synthesize(f"the {number}")
        order.append(number)
        return audio

    async def both():
        return await asyncio.gather(numbered(1), numbered(2))

    audios = asyncio.run(both())
    assert audios == [wrap_pcm16(FRAMES_OF_THE_FAKE, 22050)] * 2
    assert order == [1, 2]
    asyncio.run(synthesizer.close())


# ---- every failure is TTS_FAILED, the worker ended, the state FAILED ----


def a_failed_synthesis(tmp_path, caplog, *, command, settings=None):
    caplog.set_level(logging.WARNING)
    synthesizer = Synthesizer(settings or ready_settings(tmp_path), command=command)
    with pytest.raises(TtsError) as raised:
        asyncio.run(synthesizer.synthesize(SENTINEL))
    return synthesizer, raised.value


def test_a_worker_that_exits_before_ready_is_eof_with_its_own_status(tmp_path, caplog):
    synthesizer, error = a_failed_synthesis(tmp_path, caplog, command=a_command("exit"))

    assert error.code == "TTS_FAILED"
    assert synthesizer.state().state == "FAILED"
    assert the_warnings(caplog) == ["tts.failed code=TTS_FAILED cause=EOF status=7"]


def test_a_worker_that_dies_at_its_first_request_is_eof_with_its_own_status(
    tmp_path, caplog
):
    synthesizer, error = a_failed_synthesis(tmp_path, caplog, command=a_command("die"))

    assert error.code == "TTS_FAILED"
    assert synthesizer.state().state == "FAILED"
    assert the_warnings(caplog) == ["tts.failed code=TTS_FAILED cause=EOF status=3"]


@pytest.mark.parametrize("at", ["start", "request"], ids=["at start", "at request"])
def test_a_worker_that_falls_silent_is_timeouterror_and_killed(tmp_path, caplog, at):
    journal = tmp_path / "journal"
    synthesizer, error = a_failed_synthesis(
        tmp_path,
        caplog,
        command=a_command("hang", journal, "--hang-at", at),
        settings=ready_settings(tmp_path, tts_timeout_seconds=0.5),
    )

    assert error.code == "TTS_FAILED"
    assert synthesizer.state().state == "FAILED"
    assert the_warnings(caplog) == [
        "tts.failed code=TTS_FAILED cause=TimeoutError status=-9"
    ]


def test_a_reply_that_is_not_json_is_protocolerror_and_the_worker_killed(
    tmp_path, caplog
):
    _, _ = a_failed_synthesis(tmp_path, caplog, command=a_command("garbage"))

    assert the_warnings(caplog) == [
        "tts.failed code=TTS_FAILED cause=ProtocolError status=-9"
    ]


def test_the_answer_to_another_request_is_protocolerror(tmp_path, caplog):
    _, _ = a_failed_synthesis(tmp_path, caplog, command=a_command("wrong-id"))

    assert the_warnings(caplog) == [
        "tts.failed code=TTS_FAILED cause=ProtocolError status=-9"
    ]


def test_a_reply_of_no_frames_is_tts_failed_and_the_worker_killed(tmp_path, caplog):
    _, error = a_failed_synthesis(tmp_path, caplog, command=a_command("empty"))

    assert error.code == "TTS_FAILED"
    warning = the_warnings(caplog)[0]
    assert warning.startswith("tts.failed code=TTS_FAILED cause=")
    assert warning.endswith(" status=-9")


def test_an_error_the_reply_carries_is_the_cause(tmp_path, caplog):
    _, _ = a_failed_synthesis(tmp_path, caplog, command=a_command("error"))

    assert the_warnings(caplog) == ["tts.failed code=TTS_FAILED cause=EMPTY status=-9"]


def test_a_start_that_fails_is_file_not_found_with_status_none(tmp_path, caplog):
    _, _ = a_failed_synthesis(
        tmp_path, caplog, command=lambda fd: ("/no/such/file", str(fd))
    )

    assert the_warnings(caplog) == [
        "tts.failed code=TTS_FAILED cause=FileNotFoundError status=none"
    ]


def test_after_a_failure_the_next_request_starts_a_new_worker_and_ready_returns(
    tmp_path, caplog
):
    caplog.set_level(logging.WARNING)
    started = []

    def counting(mode):
        base = a_command(mode)

        def command(fd):
            started.append(fd)
            return base(fd)

        return command

    synthesizer = Synthesizer(ready_settings(tmp_path), command=counting("die"))

    with pytest.raises(TtsError):
        asyncio.run(synthesizer.synthesize(SENTINEL))
    assert synthesizer.state().state == "FAILED"

    synthesizer._command = counting("answer")  # the next start is one that answers
    audio = asyncio.run(synthesizer.synthesize(SENTINEL))

    assert audio == wrap_pcm16(FRAMES_OF_THE_FAKE, 22050)
    assert synthesizer.state().state == "READY"
    assert len(started) == 2  # a new worker was started
    asyncio.run(synthesizer.close())


def test_off_or_not_ready_warns_what_is_missing_and_never_a_path(tmp_path, caplog):
    caplog.set_level(logging.WARNING)
    synthesizer = Synthesizer(TtsSettings())

    with pytest.raises(TtsError) as off:
        asyncio.run(synthesizer.synthesize(SENTINEL))
    assert off.value.code == "TTS_NOT_CONFIGURED"
    assert off.value.cause == ""

    settings = ready_settings(tmp_path).model_copy(update={"tts_model": None})
    synthesizer = Synthesizer(settings)
    with pytest.raises(TtsError) as not_ready:
        asyncio.run(synthesizer.synthesize(SENTINEL))

    assert not_ready.value.code == "TTS_NOT_CONFIGURED"
    assert the_warnings(caplog) == [
        "tts.unavailable state=OFF missing=model,tokens,lexicon",
        "tts.unavailable state=NOT_READY missing=model",
    ]
    assert str(tmp_path) not in caplog.text


def test_no_word_of_the_text_reaches_a_record_or_the_streams(tmp_path, caplog, capfd):
    caplog.set_level(logging.WARNING)
    synthesizer = Synthesizer(
        ready_settings(tmp_path, tts_timeout_seconds=10), command=a_command()
    )
    asyncio.run(synthesizer.synthesize(SENTINEL))

    failing = Synthesizer(
        ready_settings(tmp_path, tts_timeout_seconds=10), command=a_command("error")
    )
    with pytest.raises(TtsError):
        asyncio.run(failing.synthesize(SENTINEL))

    assert SENTINEL not in caplog.text
    caught = capfd.readouterr()
    assert SENTINEL not in caught.out
    assert SENTINEL not in caught.err
    asyncio.run(synthesizer.close())


# ---- close: the end of the app ends the worker ----


class RecordingPopen:
    """`Popen` as the tests see it: each process it starts is kept for the test to wait for."""

    started: ClassVar[list[subprocess.Popen]] = []

    def __new__(cls, *arguments, **keywords):
        process = real_popen(*arguments, **keywords)
        RecordingPopen.started.append(process)
        return process


real_popen = subprocess.Popen


def reset_recorded_processes():
    RecordingPopen.started = []


def test_close_ends_a_worker_that_takes_sigterm_cleanly(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "memory_of_you.tts.synthesizer.subprocess.Popen", RecordingPopen
    )
    reset_recorded_processes()
    journal = tmp_path / "journal"
    synthesizer = Synthesizer(
        ready_settings(tmp_path, tts_timeout_seconds=10),
        command=a_command("answer", journal),
    )
    asyncio.run(synthesizer.synthesize(SENTINEL))
    (worker,) = RecordingPopen.started

    asyncio.run(synthesizer.close())

    assert worker.wait(timeout=10) == 0
    assert journal.read_text().strip().splitlines()[-1] == "term"


def test_close_kills_a_worker_that_ignores_sigterm(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "memory_of_you.tts.synthesizer.subprocess.Popen", RecordingPopen
    )
    reset_recorded_processes()
    synthesizer = Synthesizer(
        ready_settings(tmp_path, tts_timeout_seconds=10),
        command=a_command("answer", None, "--ignore-term"),
    )
    asyncio.run(synthesizer.synthesize(SENTINEL))
    (worker,) = RecordingPopen.started

    asyncio.run(synthesizer.close())

    assert worker.wait(timeout=10) == -9


def test_after_a_close_the_next_request_starts_a_new_worker(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "memory_of_you.tts.synthesizer.subprocess.Popen", RecordingPopen
    )
    reset_recorded_processes()
    synthesizer = Synthesizer(
        ready_settings(tmp_path, tts_timeout_seconds=10), command=a_command()
    )
    asyncio.run(synthesizer.synthesize(SENTINEL))
    asyncio.run(synthesizer.close())
    assert len(RecordingPopen.started) == 1

    asyncio.run(synthesizer.synthesize(SENTINEL))
    asyncio.run(synthesizer.close())

    assert len(RecordingPopen.started) == 2


def test_close_with_no_worker_does_nothing():
    synthesizer = Synthesizer(TtsSettings())

    asyncio.run(synthesizer.close())  # no raise, no worker
