"""The server's side of the worker: the state from the files, the worker started at the first request and kept, one synthesis at a time, every failure ending the worker, and `close()` at the end.

Text and audio are personal data: no word and no frame is written anywhere.
The only records the synthesizer makes are its two warnings, and neither
holds a path, a word or a byte; what the engine prints stops at the
worker's own `/dev/null`.
"""

import asyncio
import logging
import socket
import subprocess
import sys

from starlette.concurrency import run_in_threadpool

from memory_of_you.errors import MoyError
from memory_of_you.tts.protocol import (
    ProtocolError,
    configure_line,
    pcm_of,
    read_line,
    request_line,
)
from memory_of_you.tts.settings import TtsHealth, TtsSettings
from memory_of_you.tts.wav import wrap_pcm16

LOGGER = logging.getLogger(__name__)

# The three parts a voice is named by, in the order the settings carry them.
PARTS = ("model", "tokens", "lexicon")

# How long `close()` waits between SIGTERM and SIGKILL.
TERM_GRACE_SECONDS = 2.0


class TtsError(MoyError):
    """A synthesis failed, or cannot run as the server is set up.

    `cause` names an exception's class or what the worker did, never a
    text, as SpeechError's does; it is empty for a failure that is the
    server's setup and no one's run.
    """

    def __init__(self, code: str, message: str, cause: str, hint: str = "") -> None:
        super().__init__(code, message, hint)
        self.cause = cause


def worker_command(fd: int) -> tuple[str, str, str, str]:
    """The command the worker is started as: this interpreter, the module, and the socket's descriptor last."""
    return (sys.executable, "-m", "memory_of_you.tts.worker", str(fd))


def _end_worker(process: subprocess.Popen, parent: socket.socket) -> int:
    """The worker killed, waited for and its end of the socket closed; its return code."""
    if process.poll() is None:
        process.kill()
    code = process.wait()
    parent.close()
    return code


def _terminate_worker(process: subprocess.Popen, parent: socket.socket) -> int:
    """The worker asked to end, two seconds to take it, then SIGKILL; its return code."""
    code = 0
    try:
        if process.poll() is None:
            process.terminate()
        code = process.wait(timeout=TERM_GRACE_SECONDS)
    except subprocess.TimeoutExpired:
        process.kill()
        code = process.wait()
    finally:
        parent.close()
    return code


class _WorkerFailure(Exception):
    """A request the worker failed, with the cause the warning names."""

    def __init__(self, cause: str) -> None:
        super().__init__(cause)
        self.cause = cause


class Synthesizer:
    """One synthesis at a time; the worker started on the first request and kept for the life of the app.

    The lock belongs to the loop that serves the app, as the question's
    does. Every blocking part (the start, the write, the read, the wait)
    runs in a threadpool, so nothing blocks the loop; the engine's calls
    let go of the interpreter's lock in the worker, which is its own
    process.
    """

    def __init__(self, settings: TtsSettings, *, command=worker_command) -> None:
        self._settings = settings
        self._command = command
        self._lock = asyncio.Lock()
        self._process: subprocess.Popen | None = None
        self._parent: socket.socket | None = None
        self._file = None
        self._requests = 0
        self._failed = False

    def state(self) -> TtsHealth:
        """What health says of the reading, read from the settings alone: three paths looked at, nothing started, no raise.

        A failure is not cleared by the files coming right: that state
        stays until a request starts a worker that answers ready.
        """
        if self._failed:
            return TtsHealth("FAILED", ())
        paths = (
            self._settings.tts_model,
            self._settings.tts_tokens,
            self._settings.tts_lexicon,
        )
        if not any(paths):
            return TtsHealth("OFF", PARTS)
        missing = tuple(
            part
            for part, path in zip(PARTS, paths)
            if path is None or not path.is_file()
        )
        if missing:
            return TtsHealth("NOT_READY", missing)
        return TtsHealth("READY", ())

    async def synthesize(self, text: str) -> bytes:
        """The answer's text as a WAV of the contract, one synthesis at a time.

        The state is asked first: a server that cannot read aloud says so
        without starting anything. Then, under one lock, the worker is
        started once and kept, the request is sent, and the reply is
        checked and wrapped at the rate the worker named. A failure of any
        kind ends the worker and leaves the state FAILED; the next request
        starts a new one.
        """
        health = self.state()
        if health.state in ("OFF", "NOT_READY"):
            LOGGER.warning(
                "tts.unavailable state=%s missing=%s",
                health.state,
                ",".join(health.missing),
            )
            raise TtsError(
                "TTS_NOT_CONFIGURED",
                f"Reading aloud is not set up: {', '.join(health.missing)} missing.",
                "",
            )
        async with self._lock:
            if self._process is None:
                await self._start()
            self._requests += 1
            id_ = self._requests
            try:
                pcm, rate = await run_in_threadpool(self._ask, id_, text)
            except _WorkerFailure as failure:
                raise await self._failed_request(failure.cause) from None
            except EOFError:
                raise await self._failed_request("EOF") from None
            except (ProtocolError, TimeoutError) as error:
                raise await self._failed_request(type(error).__name__) from None
            except OSError as error:
                raise await self._failed_request(self._cause_of(error)) from None
            return wrap_pcm16(pcm, rate)

    async def close(self) -> None:
        """The worker ended: SIGTERM, two seconds, then SIGKILL, under the lock so a synthesis in flight is waited for; never raises, and nothing without a worker."""
        async with self._lock:
            if self._process is None:
                return
            process, parent = self._process, self._parent
            self._forget_worker()
            try:
                await run_in_threadpool(_terminate_worker, process, parent)
            except Exception as error:  # noqa: BLE001 - the end of the app is not the place to raise
                LOGGER.debug("tts.close_failed cause=%s", type(error).__name__)

    def _forget_worker(self) -> None:
        self._process = None
        self._parent = None
        self._file = None

    # ---- the start ----

    async def _start(self) -> None:
        """The worker started, the configuration sent, and `ready` waited for; any failure is one warning and `TTS_FAILED`.

        The worker is taken into the synthesizer's hands the moment it
        exists, so every failure of the start ends a worker that is there
        and only a start that never became one ends nothing.
        """
        process = None
        try:
            process, parent, file = await run_in_threadpool(self._spawn)
            self._process, self._parent, self._file = process, parent, file
            reply = await run_in_threadpool(self._ready_reply)
        except OSError as error:
            if process is None:
                raise await self._failed_no_worker(type(error).__name__) from None
            raise await self._failed_request(self._cause_of(error)) from None
        except EOFError:
            raise await self._failed_request("EOF") from None
        except (ProtocolError, TimeoutError) as error:
            raise await self._failed_request(type(error).__name__) from None
        if reply.get("ready") is not True:
            cause = str(reply.get("error", "ProtocolError")).split(":", 1)[0]
            raise await self._failed_request(cause)
        self._failed = False

    def _adopt(self, process, parent, file) -> None:
        """The worker taken into the hands, so the failures that follow end it."""
        self._process = process
        self._parent = parent
        self._file = file

    def _cause_of(self, error: Exception) -> str:
        """The cause a failure of the pipe is named by: a worker that has ended is `EOF`, however the kernel reported its end; anything else is the exception's class."""
        if self._process is not None and self._process.poll() is not None:
            return "EOF"
        return type(error).__name__

    def _spawn(self):
        """The pair of sockets and the child on its own end; nothing is said to it yet."""
        parent, child = socket.socketpair()
        try:
            process = subprocess.Popen(
                self._command(child.fileno()),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                pass_fds=(child.fileno(),),
            )
        except OSError:
            parent.close()
            child.close()
            raise
        child.close()  # the parent keeps its end alone, so an end names the worker
        # The timeout is the socket's, counted again at every read.
        parent.settimeout(self._settings.tts_timeout_seconds)
        file = parent.makefile("rb", buffering=0)
        return process, parent, file

    def _ready_reply(self) -> dict:
        """The configuration sent and the first reply read."""
        assert self._parent is not None and self._file is not None
        self._parent.sendall(configure_line(self._settings))
        return read_line(self._file)

    # ---- the request ----

    def _ask(self, id_: int, text: str) -> tuple[bytes, int]:
        """One request sent and its reply read; the failures of the protocol rise as they are."""
        assert self._parent is not None and self._file is not None
        self._parent.sendall(request_line(id_, text))
        reply = read_line(self._file)
        if reply.get("id") != id_:
            raise ProtocolError("the reply answered another request")
        if "error" in reply:
            raise _WorkerFailure(str(reply["error"]))
        return pcm_of(reply, id_)

    # ---- the failures ----

    async def _failed_request(self, cause: str) -> TtsError:
        """The worker ended (killed, waited for, its socket closed), the state FAILED, and one warning with the cause and the status."""
        status = "none"
        if self._process is not None:
            process, parent = self._process, self._parent
            self._forget_worker()
            try:
                status = await run_in_threadpool(_end_worker, process, parent)
            except Exception:  # noqa: BLE001 - a worker that cannot be ended is no reason to raise into the route
                status = "none"
        self._failed = True
        LOGGER.warning("tts.failed code=TTS_FAILED cause=%s status=%s", cause, status)
        return TtsError("TTS_FAILED", f"Reading aloud failed ({cause}).", cause)

    async def _failed_no_worker(self, cause: str) -> TtsError:
        """A start that never became a worker: one warning, the status none, and the state FAILED."""
        self._failed = True
        LOGGER.warning("tts.failed code=TTS_FAILED cause=%s status=none", cause)
        return TtsError("TTS_FAILED", f"Reading aloud failed ({cause}).", cause)
