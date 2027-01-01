"""The transcriber: what health says, the one lock, the load on first use, and the decode in the threadpool.

Audio and transcripts are personal data: no sample and no word is written
anywhere. The only records the transcriber makes are its two warnings, and
neither holds a path, a sample or a word.
"""

import asyncio
import logging

from starlette.concurrency import run_in_threadpool

from memory_of_you.errors import MoyError
from memory_of_you.speech.audio import read_wav
from memory_of_you.speech.engine import Recognizer, RecognizerFactory, whisper
from memory_of_you.speech.settings import SpeechHealth, SpeechSettings
from memory_of_you.speech.text import clean

LOGGER = logging.getLogger(__name__)

# The three parts a model is named by, in the order the settings carry them.
PARTS = ("encoder", "decoder", "tokens")


class SpeechError(MoyError):
    """A transcription failed, or cannot run as the server is set up.

    `cause` names the exception's class, never its text, as GraphError's
    does; it is empty for a failure that no exception raised.
    """

    def __init__(self, code: str, message: str, cause: str, hint: str = "") -> None:
        super().__init__(code, message, hint)
        self.cause = cause


class Transcriber:
    """One transcription at a time; the recognizer loaded on first use and kept for the life of the process.

    The lock belongs to the loop that serves the app, as the question's
    does. The engine's calls let go of the interpreter's lock, so by that
    reading the server answers the rest of the page while one runs; only a
    walk sees it.
    """

    def __init__(
        self, settings: SpeechSettings, *, make: RecognizerFactory = whisper
    ) -> None:
        self._settings = settings
        self._make = make
        self._recognizer: Recognizer | None = None
        self._lock = asyncio.Lock()

    def state(self) -> SpeechHealth:
        """What health says of speech, read from the settings alone: three paths looked at, nothing loaded, no raise."""
        paths = (
            self._settings.speech_encoder,
            self._settings.speech_decoder,
            self._settings.speech_tokens,
        )
        if not any(paths):
            return SpeechHealth("OFF", language_of(self._settings), PARTS)
        missing = tuple(
            part
            for part, path in zip(PARTS, paths)
            if path is None or not path.is_file()
        )
        if missing:
            return SpeechHealth("NOT_READY", language_of(self._settings), missing)
        return SpeechHealth("READY", language_of(self._settings), ())

    async def transcribe(self, data: bytes) -> str:
        """The text of a WAV of the contract, one transcription at a time.

        The state is asked before the body is read: a server that cannot
        transcribe says so without opening what was sent. A bad container
        rises as it is, before the lock is taken. Then, under one lock, the
        recognizer is built once and the decode runs in the threadpool; a
        load that failed is tried again the next time, and a decode that
        failed leaves the recognizer loaded. The text is checked after the
        lock, so the next request waits on no character of it.
        """
        health = self.state()
        if health.state != "READY":
            LOGGER.warning(
                "speech.unavailable state=%s missing=%s",
                health.state,
                ",".join(health.missing),
            )
            raise SpeechError(
                "SPEECH_NOT_CONFIGURED",
                f"Speech recognition is not set up: {', '.join(health.missing)} missing.",
                "",
            )
        samples = read_wav(data)
        async with self._lock:
            if self._recognizer is None:
                self._recognizer = await self._load()
            try:
                text = await run_in_threadpool(self._recognizer.decode, samples)
            except Exception as error:  # noqa: BLE001 - the engine's own failure, mapped and named by its class
                raise failed(error) from None
        return clean(text)

    async def _load(self) -> Recognizer:
        """The recognizer, built in the threadpool on the first use; a failure is mapped and leaves nothing loaded."""
        try:
            return await run_in_threadpool(self._make, self._settings)
        except Exception as error:  # noqa: BLE001 - a model the engine cannot load, mapped and named by its class
            raise failed(error) from None


def language_of(settings: SpeechSettings) -> str | None:
    """The language in force: the code the setting fixes, or None while the model detects."""
    return settings.speech_language or None


def failed(error: Exception) -> SpeechError:
    """The `SPEECH_FAILED` of a load or a decode that raised: one warning naming the class, and nothing of the exception's text."""
    cause = type(error).__name__
    LOGGER.warning("speech.failed code=SPEECH_FAILED cause=%s", cause)
    return SpeechError("SPEECH_FAILED", f"Speech recognition failed ({cause}).", cause)
