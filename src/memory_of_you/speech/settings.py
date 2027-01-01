"""The speech settings: the three files of the model, the language, the threads, and the audio route's own body limit."""

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import Field

from memory_of_you.settings import AppSettings

SpeechState = Literal["OFF", "NOT_READY", "READY"]


class SpeechSettings(AppSettings):
    """What speech needs to be set up: three files of one Whisper model exported to ONNX, named by the owner.

    No setting is a name to download: the server never fetches a model.
    `speech_language` left empty lets the model detect the language; a code
    such as `en` fixes it. `speech_max_bytes` guards `/api/transcriptions`
    alone, twice as `max_body_bytes` guards the rest, and is above zero for
    the same reason that one is.
    """

    speech_encoder: Path | None = None  # MOY_SPEECH_ENCODER
    speech_decoder: Path | None = None  # MOY_SPEECH_DECODER
    speech_tokens: Path | None = None  # MOY_SPEECH_TOKENS
    speech_language: str = ""  # MOY_SPEECH_LANGUAGE; "" lets the model detect
    speech_threads: int = Field(default=4, ge=1)  # MOY_SPEECH_THREADS
    speech_max_bytes: int = Field(default=2 * 1024 * 1024, gt=0)  # MOY_SPEECH_MAX_BYTES


@dataclass(frozen=True, slots=True)
class SpeechHealth:
    """What health says of speech: its state, the language in force, and the parts missing.

    `missing` names the parts by their setting and never a path: empty for
    OFF, where no part is asked of, and for READY, where all three are there.
    """

    state: SpeechState
    language: str | None  # None while the model detects
    missing: tuple[str, ...]
