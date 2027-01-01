"""The child that decodes a voice note, and the cut that keeps every piece under the engine's limit (SPEC-telegram-media.md, Behaviours 10 and 11; decisions 2 and 3).

The child is started nowhere else. It is given the note's bytes through one
pipe and hands the samples back through another: no path, no shell, and no
protocol but the pipe.
"""

import array
import asyncio
import contextlib
import sys
from collections.abc import Callable, Sequence
from typing import Protocol

from memory_of_you.media import Left

SAMPLE_RATE = 16_000
# One frame of the cut: 320 samples, 20 milliseconds.
FRAME = 320
# s16le, one channel: 32000 bytes of output a second.
BYTES_PER_SECOND = 2 * SAMPLE_RATE
# Every piece but the last ends between 20 and 28 seconds after the last cut,
# under the engine's 29.5 (Source facts, 13).
PIECE_MIN_SECONDS = 20
PIECE_MAX_SECONDS = 28
_CHUNK = 65536


class Decoder(Protocol):
    """What a voice note runs through: the engine's own decoder, or a stand-in."""

    def pcm(self, data: bytes, seconds: int) -> array.array:
        """The first `seconds` of `data` as floats in [-1, 1], one channel, 16000 a second; blocking, in a thread."""
        ...


type DecoderFactory = Callable[[str], Decoder]


def ffmpeg(program: str, *, timeout: float = 60.0) -> Decoder:
    """The decoder that runs the owner's program over a pipe; the only place a child process is started."""
    return _Program(program, timeout)


class _Program:
    """One child per note: the bytes in, the samples out, a bound on the output and a bound on the time."""

    def __init__(self, program: str, timeout: float) -> None:
        self._program = program
        self._timeout = timeout

    def pcm(self, data: bytes, seconds: int) -> array.array:
        """Decode in a thread of the caller's choosing; the child runs on a loop of its own."""
        return asyncio.run(_decode(self._program, data, seconds, self._timeout))


def _command(program: str, seconds: int) -> list[str]:
    """The one command, built as a list and never through a shell: the note comes in as a pipe and the samples go out as one, and no path of the note is in it."""
    return [
        program,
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
        str(seconds),
        "pipe:1",
    ]


async def _decode(
    program: str, data: bytes, seconds: int, timeout: float
) -> array.array:
    """One note through one child: the bytes fed to its standard input, at most one second more than was asked taken from its standard output, and the child killed, never asked, when the bound or the time runs out."""
    child = await asyncio.create_subprocess_exec(
        *_command(program, seconds + 1),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        env={"LC_ALL": "C"},
        cwd="/",
    )
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    bound = (seconds + 1) * BYTES_PER_SECOND
    chunks: list[bytes] = []
    hit_bound = False

    async def feed() -> None:
        try:
            child.stdin.write(data)
            await child.stdin.drain()
        except (BrokenPipeError, ConnectionResetError):
            pass  # the child is gone: it failed, or the bound or the timeout killed it
        finally:
            if not child.stdin.is_closing():
                child.stdin.close()

    async def take() -> None:
        nonlocal hit_bound
        remaining = bound
        while remaining > 0:
            block = await child.stdout.read(min(remaining, _CHUNK))
            if not block:
                return
            chunks.append(block)
            remaining -= len(block)
        hit_bound = True

    feed_task = asyncio.create_task(feed())
    timed_out = False
    try:
        await asyncio.wait_for(take(), timeout=timeout)
    except TimeoutError:
        timed_out = True
    if hit_bound or timed_out:
        await _kill(child)
    await feed_task
    if not timed_out and not hit_bound:
        # The child closed its output; it has to end within the time it was given.
        delay = deadline - loop.time()
        try:
            await asyncio.wait_for(child.wait(), timeout=max(delay, 0.0))
        except TimeoutError:
            await _kill(child)
            timed_out = True
    if timed_out:
        raise Left("decoder")
    if hit_bound:
        return _floats(b"".join(chunks))
    if child.returncode != 0:
        raise Left("decoder")
    samples = _floats(b"".join(chunks))
    if len(samples) < FRAME:
        raise Left("decoder")
    return samples


async def _kill(child: asyncio.subprocess.Process) -> None:
    """The child is killed, never asked, and waited for."""
    with contextlib.suppress(ProcessLookupError):
        child.kill()
    with contextlib.suppress(Exception):
        await child.wait()


def _floats(pcm: bytes) -> array.array:
    """s16le bytes as floats in [-1, 1], one channel: every signed 16-bit sample divided by 32768."""
    whole = len(pcm) - len(pcm) % 2
    shorts = array.array("h", pcm[:whole])
    if sys.byteorder == "big":
        shorts.byteswap()
    return array.array("f", [value / 32768 for value in shorts])


def cut(samples: Sequence[float]) -> list[array.array]:
    """The pieces: a note of 28 seconds or less whole, and each next cut at the frame of 320 with the least energy among the frames that begin from 20 to 28 seconds after the last cut, the earliest of them on a tie. Every piece but the last is between 20 and 28 seconds."""
    points = [0]
    window = PIECE_MAX_SECONDS * SAMPLE_RATE
    while len(samples) - points[-1] > window:
        start = points[-1]
        first = (start + PIECE_MIN_SECONDS * SAMPLE_RATE) // FRAME
        last = (start + window) // FRAME
        quietest = min(
            range(first, last + 1), key=lambda frame: (_energy(samples, frame), frame)
        )
        points.append(quietest * FRAME)
    return [
        array.array("f", samples[at : points[index + 1]])
        for index, at in enumerate(points[:-1])
    ] + [array.array("f", samples[points[-1] :])]


def _energy(samples: Sequence[float], frame: int) -> float:
    """The energy of one frame, counted as the sum of the squares of its samples."""
    return sum(value * value for value in samples[frame * FRAME : (frame + 1) * FRAME])
