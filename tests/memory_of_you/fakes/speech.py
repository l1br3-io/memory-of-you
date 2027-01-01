"""The speech fakes: a Recognizer that says what it is told, and the factories the tests script.

The engine's model files are the owner's download, so no test of the module
builds the real recognizer; these stand in at the `Recognizer` boundary the
`Transcriber` is built on.
"""

import threading
from collections.abc import Sequence

from memory_of_you.speech.settings import SpeechSettings


class FakeRecognizer:
    """The Recognizer as a test scripts it: it says what it was told, or raises it, and counts its decodes.

    `timeline` holds "start" and "end" in the order the decodes ran, so a
    test can see one transcription end before the next begins.
    """

    def __init__(
        self, transcript: str = "the transcript", error: Exception | None = None
    ) -> None:
        self.transcript = transcript
        self.error = error
        self.decodes = 0
        self.timeline: list[str] = []

    def decode(self, samples: Sequence[float]) -> str:
        self.decodes += 1
        self.timeline.append("start")
        if self.error is not None:
            raise self.error
        self.timeline.append("end")
        return self.transcript


class FakeFactory:
    """The RecognizerFactory as a test gives it: it counts its calls and answers with its recognizer, or raises its error."""

    def __init__(
        self, recognizer: FakeRecognizer | None = None, error: Exception | None = None
    ) -> None:
        self.calls = 0
        self.error = error
        self.recognizer = recognizer if recognizer is not None else FakeRecognizer()

    def __call__(self, settings: SpeechSettings) -> FakeRecognizer:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.recognizer


class BlockingRecognizer:
    """A Recognizer whose decode waits on an event, so a test can hold one transcription open while the next asks.

    It sets `started` when its first decode begins; the test releases it and
    reads `timeline` to see the second's decode begin after the first's end.
    """

    def __init__(self) -> None:
        self.transcript = "the transcript"
        self.started = threading.Event()
        self.release = threading.Event()
        self.decodes = 0
        self.timeline: list[str] = []

    def decode(self, samples: Sequence[float]) -> str:
        self.decodes += 1
        self.timeline.append("start")
        self.started.set()
        if not self.release.wait(timeout=30):
            raise TimeoutError("the test never released the decode")
        self.timeline.append("end")
        return self.transcript
