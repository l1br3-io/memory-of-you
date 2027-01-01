"""The engine behind one function: the only place `sherpa_onnx` is imported, so a server with no speech settings never loads it."""

from collections.abc import Callable, Sequence
from typing import Protocol

from memory_of_you.speech.audio import SAMPLE_RATE
from memory_of_you.speech.settings import SpeechSettings


class Recognizer(Protocol):
    """What a transcription runs on: the engine's own decoding, or a fake of it in the tests."""

    def decode(self, samples: Sequence[float]) -> str:
        """Transcribe the samples and give the text back; blocking, so the caller runs it in a thread."""
        ...


type RecognizerFactory = Callable[[SpeechSettings], Recognizer]


class _Whisper:
    """The recognizer the engine's factory made, with the one call the transcriber needs.

    The engine raises as it raises: a file that is not a Whisper export is
    its failure to name, and the transcriber maps it.
    """

    def __init__(self, recognizer: object) -> None:
        self._recognizer = recognizer

    def decode(self, samples: Sequence[float]) -> str:
        stream = self._recognizer.create_stream()
        stream.accept_waveform(SAMPLE_RATE, samples)
        self._recognizer.decode_stream(stream)
        return stream.result.text


def whisper(settings: SpeechSettings) -> Recognizer:
    """Build the recognizer from the three files the settings name.

    The import sits inside the function: the package is loaded on every
    start, the engine only when a transcription first needs it. The call
    passes the three paths as strings, the language (empty lets the model
    detect it) and the threads, and leaves `task`, `decoding_method` and
    `provider` at the engine's own defaults.
    """
    import sherpa_onnx

    return _Whisper(
        sherpa_onnx.OfflineRecognizer.from_whisper(
            encoder=str(settings.speech_encoder),
            decoder=str(settings.speech_decoder),
            tokens=str(settings.speech_tokens),
            language=settings.speech_language,
            num_threads=settings.speech_threads,
        )
    )
