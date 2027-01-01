"""A voice note to a transcript (SPEC-telegram-media.md, Behaviours 7 and 12; decisions 2, 3, 12 and 13).

The program is looked up and the engine made once, in a thread, before the
first note is decoded and only when there is one; every decode runs in a
thread, one piece after the other, and the event loop is never held by one.
"""

import asyncio
import shutil

from memory_of_you.media import Left, MediaError
from memory_of_you.media.decode import DecoderFactory, cut, ffmpeg
from memory_of_you.media.settings import MediaSettings
from memory_of_you.media.text import tidy
from memory_of_you.speech import (
    Recognizer,
    RecognizerFactory,
    SpeechHealth,
    Transcriber,
    whisper,
)

ENGINE_HINT = (
    "Set MOY_SPEECH_ENCODER, MOY_SPEECH_DECODER and MOY_SPEECH_TOKENS to the"
    " three files of one Whisper model exported to ONNX"
)


class VoiceReader:
    """The reader of voice notes: the engine made once, when the first note needs it, and every note decoded to the cap and cut under the engine's limit."""

    def __init__(
        self,
        settings: MediaSettings,
        *,
        make: RecognizerFactory = whisper,
        decoder: DecoderFactory = ffmpeg,
    ) -> None:
        self._settings = settings
        self._make = make
        self._decoder_factory = decoder
        self._transcriber = Transcriber(settings)
        self._decoder = None
        self._recognizer: Recognizer | None = None

    def state(self) -> SpeechHealth:
        """Speech's own answer, read from the settings alone: nothing loaded, nothing raised."""
        return self._transcriber.state()

    async def transcribe(self, data: bytes, *, seconds: int | None = None) -> str:
        """The transcript of one note's bytes: decoded to the cap and one second more, cut, each piece decoded by the engine in a thread, one after the other, and the texts joined by a space and tidied, never cut to a length. `seconds` is the note's own length by the export; past the cap, the transcript ends with the marker of the cut."""
        program, recognizer = await self._prepare()
        cap = self._settings.media_voice_max_seconds
        samples = await asyncio.to_thread(program.pcm, data, cap)
        texts = []
        for piece in cut(samples):
            try:
                texts.append(await asyncio.to_thread(recognizer.decode, piece))
            except Exception:  # noqa: BLE001 - the engine's own failure, its text never travels
                raise Left("engine") from None
        transcript = tidy(" ".join(texts))
        if not transcript:
            raise Left("no text")
        if seconds is not None and seconds > cap:
            transcript = f"{transcript} {_marker(cap)}"
        return transcript

    async def _prepare(self) -> tuple[object, Recognizer]:
        """The decoder and the engine, each made once, in a thread: no program stops the note before the engine is made, and an engine that cannot be made stops it before anything is decoded."""
        if self._decoder is not None and self._recognizer is not None:
            return self._decoder, self._recognizer
        found = await asyncio.to_thread(shutil.which, self._settings.media_ffmpeg)
        if found is None:
            raise MediaError(
                "MEDIA_DECODER_MISSING",
                "The decoder program is not on the path",
                "Set MOY_MEDIA_FFMPEG to the program that decodes a voice note",
            )
        self._decoder = self._decoder_factory(found)
        try:
            self._recognizer = await asyncio.to_thread(self._make, self._settings)
        except Exception:  # noqa: BLE001 - a model the engine cannot load, its text never travels
            raise MediaError(
                "MEDIA_ENGINE_FAILED", "The speech engine cannot be made", ENGINE_HINT
            ) from None
        return self._decoder, self._recognizer


def _marker(cap: int) -> str:
    """The note's cap, as minutes and seconds, in brackets."""
    return f"[cut at {cap // 60}:{cap % 60:02d}]"
