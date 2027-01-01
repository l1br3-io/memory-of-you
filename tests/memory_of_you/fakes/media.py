"""The fakes the media tests stand in with: a decoder, a recognizer and a describer.

The fakes live under `tests/` alone, and the protocols they satisfy are
structural, so none of them imports the package it stands in for.
"""

import array
from collections.abc import Sequence

from memory_of_you.media.decode import SAMPLE_RATE
from memory_of_you.media.text import tidy
from memory_of_you.speech.settings import SpeechHealth


class FakeDecoder:
    """The decoder a test scripts: the PCM it was told of, for as many seconds as it is asked, every ask recorded."""

    def __init__(self, seconds: int) -> None:
        self._seconds = seconds
        self.asked: list[tuple[bytes, int]] = []

    def pcm(self, data: bytes, seconds: int) -> array.array:
        """Silence for the seconds asked, bounded by the note's own length."""
        self.asked.append((data, seconds))
        return array.array("f", [0.0]) * (min(seconds, self._seconds) * SAMPLE_RATE)


class FakeRecognizer:
    """The engine a test scripts: one text per call, in order, a raise on the call named, and the length of every batch of samples it saw."""

    def __init__(self, texts: Sequence[str], *, raises_on: int | None = None) -> None:
        self.texts = list(texts)
        self.raises_on = raises_on
        self.seen: list[int] = []

    def decode(self, samples: Sequence[float]) -> str:
        self.seen.append(len(samples))
        at = len(self.seen) - 1
        if at == self.raises_on:
            raise RuntimeError("the engine failed")
        return self.texts[at] if at < len(self.texts) else ""


class FakeDescriber:
    """The describer a test scripts: one description for every image, or a raise, every image recorded."""

    def __init__(
        self, description: str = "", *, error: Exception | None = None
    ) -> None:
        self.description = description
        self.error = error
        self.images: list[tuple[bytes, str]] = []

    async def describe(self, image: bytes, mime_type: str) -> str:
        self.images.append((image, mime_type))
        if self.error is not None:
            raise self.error
        # The real describer returns the answer tidied to 600 characters.
        return tidy(self.description, 600)


def made_once(recognizer):
    """A factory that hands out one recognizer and counts its calls."""
    calls: list[object] = []

    def make(settings):
        calls.append(settings)
        return recognizer

    make.calls = calls
    return make


def never_made(error: Exception):
    """A factory that refuses: the engine cannot be made."""

    def make(settings):
        raise error

    return make


class FakeVoiceReader:
    """The voice reader a test scripts: one answer of state, texts per note in order or a raise, and every ask recorded."""

    def __init__(self, health: str = "READY", texts: Sequence[str] = ()) -> None:
        self._health = health
        self.texts = list(texts)
        self.state_calls = 0
        self.asked: list[tuple[bytes, int | None]] = []

    def state(self) -> SpeechHealth:
        self.state_calls += 1
        return SpeechHealth(self._health, None, ())

    async def transcribe(self, data: bytes, *, seconds: int | None = None) -> str:
        self.asked.append((data, seconds))
        at = len(self.asked) - 1
        # The real reader returns the transcript tidied; the fake gives back
        # the same thing a caller would hold.
        return tidy(self.texts[at]) if at < len(self.texts) else ""
