"""The child process and the cut (SPEC-telegram-media.md, Task 5): the command as a list, the environment of one variable, the bounds of output and time, floats from PCM, and the quietest frame.

Every stand-in child is a shell script the test wrote: these tests prove the
pipe, the environment and the kill, and nothing about `ffmpeg` itself.
"""

import array
from pathlib import Path

import pytest

from memory_of_you.media import Left
from memory_of_you.media.decode import (
    FRAME,
    SAMPLE_RATE,
    _command,
    cut,
    ffmpeg,
)

# A record-and-answer stand-in: it writes its working directory, its
# environment and its arguments to a file, drains its standard input, and
# answers with 400 samples of two known values. The record's path is spliced
# in by hand, since the braces are the shell's.
ANSWER = """#!/bin/sh
PATH=/usr/bin:/bin
export PATH
{
  pwd
  env
  for arg in "$@"; do echo "ARG $arg"; done
} > @RECORD@ 2>&1
cat >/dev/null
i=0
while [ $i -lt 200 ]; do printf '\\001\\000\\002\\000'; i=$((i+1)); done
"""
FAILS = "#!/bin/sh\ncat >/dev/null\nexit 3\n"
SAYS_NOTHING = "#!/bin/sh\ncat >/dev/null\nexit 0\n"
HANGS = "#!/bin/sh\nexec sleep 30\n"
FLOODS = """#!/bin/sh
PATH=/usr/bin:/bin
export PATH
cat >/dev/null
i=0
while [ $i -lt 100000 ]; do printf 'AAAA'; i=$((i+1)); done
"""


def _stand_in(tmp_path: Path, body: str, name: str) -> str:
    script = tmp_path / name
    script.write_text(body)
    script.chmod(0o755)
    return str(script)


def _answerer(tmp_path: Path) -> str:
    record = tmp_path / "record.txt"
    return _stand_in(tmp_path, ANSWER.replace("@RECORD@", str(record)), "answer.sh")


# ---- The command, as a list, for a program and a cap ----


def test_the_command_is_the_spec_line_as_a_list():
    command = _command("/usr/bin/ffmpeg", 601)

    assert command == [
        "/usr/bin/ffmpeg",
        "-nostdin",
        "-loglevel",
        "error",
        "-protocol_whitelist",
        "pipe",
        "-f",
        "ogg",
        "-i",
        "pipe:0",
        "-map",
        "0:a:0",
        "-vn",
        "-f",
        "s16le",
        "-acodec",
        "pcm_s16le",
        "-ar",
        "16000",
        "-ac",
        "1",
        "-t",
        "601",
        "pipe:1",
    ]


def test_a_child_is_asked_for_the_cap_and_one_second_over_a_pipe(tmp_path):
    program = _answerer(tmp_path)
    record = tmp_path / "record.txt"

    samples = ffmpeg(program).pcm(b"\x00\x00" * 100, 1)

    assert len(samples) == 400
    assert record.is_file()
    lines = record.read_text().splitlines()
    assert lines[0] == "/"
    assert "LC_ALL=C" in lines
    for marker in ("FFREPORT", "LD_PRELOAD=", "http_proxy=", "https_proxy="):
        assert not any(line.startswith(marker) for line in lines), marker
    args = [line[4:] for line in lines if line.startswith("ARG ")]
    assert args == _command(program, 2)[1:]
    assert args[-2] == "2"
    assert args[-1] == "pipe:1"


def test_the_parent_environment_reaches_no_child(tmp_path, monkeypatch):
    program = _answerer(tmp_path)
    record = tmp_path / "record.txt"
    monkeypatch.setenv("FFREPORT", "1")
    monkeypatch.setenv("LD_PRELOAD", "/tmp/naughty.so")
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")
    monkeypatch.setenv("https_proxy", "http://127.0.0.1:9")

    ffmpeg(program).pcm(b"\x00\x00" * 100, 1)

    lines = record.read_text().splitlines()
    assert "FFREPORT=1" not in lines
    assert not any(line.startswith("LD_PRELOAD=") for line in lines)
    assert not any("proxy=" in line for line in lines)


# ---- Floats from PCM ----


def test_the_output_is_turned_into_floats_by_32768(tmp_path):
    program = _stand_in(
        tmp_path,
        "#!/bin/sh\n"
        "cat >/dev/null\n"
        "i=0\n"
        "while [ $i -lt 200 ]; do printf '\\001\\000\\377\\177\\000\\200'; "
        "i=$((i+1)); done\n",
        "waves.sh",
    )

    samples = ffmpeg(program).pcm(b"\x00\x00", 1)

    assert len(samples) == 600
    assert isinstance(samples, array.array)
    assert samples[0] == pytest.approx(1 / 32768)
    assert samples[1] == pytest.approx(32767 / 32768)
    assert samples[2] == pytest.approx(-1.0)
    assert all(-1.0 <= value <= 1.0 for value in samples)


# ---- The ways a child leaves the note `decoder` ----


def test_a_child_that_fails_leaves_the_note_decoder(tmp_path):
    program = _stand_in(tmp_path, FAILS, "fails.sh")

    with pytest.raises(Left) as raised:
        ffmpeg(program).pcm(b"\x00\x00" * 100, 1)

    assert raised.value.reason == "decoder"


def test_a_child_that_says_nothing_leaves_the_note_decoder(tmp_path):
    program = _stand_in(tmp_path, SAYS_NOTHING, "silent.sh")

    with pytest.raises(Left) as raised:
        ffmpeg(program).pcm(b"\x00\x00" * 100, 1)

    assert raised.value.reason == "decoder"


def test_a_child_that_hangs_is_killed_and_leaves_the_note_decoder(tmp_path):
    program = _stand_in(tmp_path, HANGS, "hangs.sh")

    with pytest.raises(Left) as raised:
        ffmpeg(program, timeout=0.5).pcm(b"\x00\x00" * 100, 1)

    assert raised.value.reason == "decoder"


def test_a_child_that_floods_is_killed_at_the_bound_and_what_was_read_is_kept(
    tmp_path,
):
    program = _stand_in(tmp_path, FLOODS, "floods.sh")

    samples = ffmpeg(program, timeout=30.0).pcm(b"\x00\x00" * 100, 1)

    assert len(samples) == 2 * SAMPLE_RATE  # the bound: (1 + 1) seconds of 16000


# ---- The cut ----


def _silence(seconds: float) -> array.array:
    return array.array("f", [0.0]) * int(seconds * SAMPLE_RATE)


def _loud(seconds: float) -> array.array:
    return array.array("f", [1.0]) * int(seconds * SAMPLE_RATE)


def test_a_note_of_28_seconds_or_less_is_not_cut():
    whole = _silence(28)

    pieces = cut(whole)

    assert len(pieces) == 1
    assert pieces[0] == whole


def test_a_note_over_28_seconds_is_cut_at_20_seconds_of_silence():
    samples = _silence(28) + _silence(0.001)

    pieces = cut(samples)

    assert len(pieces) == 2
    assert len(pieces[0]) == 20 * SAMPLE_RATE
    assert len(pieces[1]) == len(samples) - len(pieces[0])


def test_a_tie_is_cut_at_the_earliest_frame():
    pieces = cut(_silence(40))

    assert len(pieces[0]) == 20 * SAMPLE_RATE  # every frame ties at zero


def test_silence_in_the_window_is_found_all_the_same():
    samples = _loud(30)
    quiet_at = 24 * SAMPLE_RATE
    samples[quiet_at : quiet_at + FRAME] = array.array("f", [0.0] * FRAME)

    pieces = cut(samples)

    assert len(pieces) == 2
    assert len(pieces[0]) == quiet_at


def test_the_earliest_of_two_quiet_frames_is_taken():
    samples = _loud(30)
    first_at = 24 * SAMPLE_RATE
    second_at = 26 * SAMPLE_RATE
    for at in (first_at, second_at):
        samples[at : at + FRAME] = array.array("f", [0.0] * FRAME)

    pieces = cut(samples)

    assert len(pieces) == 2
    assert len(pieces[0]) == first_at


def test_a_note_of_ten_minutes_is_cut_under_the_limit_and_reassembles():
    seconds = 600
    samples = _silence(seconds)

    pieces = cut(samples)

    assert len(pieces) > 1
    assert all(len(piece) <= 28 * SAMPLE_RATE + FRAME for piece in pieces)
    assert sum(len(piece) for piece in pieces) == len(samples)
    assert b"".join(piece.tobytes() for piece in pieces) == samples.tobytes()
