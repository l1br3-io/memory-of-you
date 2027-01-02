"""The reading's fakes: the synthesizer the api tests script, as fakes/speech.py is the recognizer's.

The engine's model files are the owner's download and its worker is a
process of its own, so no test of the route builds the real synthesizer;
these stand in at the boundary the app is built on.
"""

from memory_of_you.tts.settings import TtsHealth


class FakeSynthesizer:
    """The Synthesizer as a test scripts it: `state()` as it was set, `synthesize` returning what it was set or raising it, and `close()` recorded."""

    def __init__(
        self,
        health: TtsHealth | None = None,
        audio: bytes = b"",
        error: Exception | None = None,
    ) -> None:
        self.health = (
            health
            if health is not None
            else TtsHealth("OFF", ("model", "tokens", "lexicon"))
        )
        self.audio = audio
        self.error = error
        self.calls: list[str] = []
        self.closes = 0

    def state(self) -> TtsHealth:
        return self.health

    async def synthesize(self, text: str) -> bytes:
        self.calls.append(text)
        if self.error is not None:
            raise self.error
        return self.audio

    async def close(self) -> None:
        self.closes += 1
