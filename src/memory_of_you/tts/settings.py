"""The reading's settings: the four files of the voice and the four limits of a request."""

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import Field

from memory_of_you.settings import AppSettings

TtsState = Literal["OFF", "NOT_READY", "READY", "FAILED"]


class TtsSettings(AppSettings):
    """What reading aloud needs: a voice, its tokens and its lexicon, the normalisation rule beside them, and the limits of a request.

    No setting is a name to download: the server never fetches a model. The
    rule is optional: a voice that reads numbers as words needs no rule, and
    an empty setting hands the engine none.
    """

    tts_model: Path | None = None  # MOY_TTS_MODEL
    tts_tokens: Path | None = None  # MOY_TTS_TOKENS
    tts_lexicon: Path | None = None  # MOY_TTS_LEXICON
    tts_rule_fsts: Path | None = None  # MOY_TTS_RULE_FSTS; optional
    tts_speaker: int = Field(default=0, ge=0)  # MOY_TTS_SPEAKER
    tts_threads: int = Field(default=4, ge=1)  # MOY_TTS_THREADS
    tts_max_chars: int = Field(default=1000, gt=0)  # MOY_TTS_MAX_CHARS
    tts_timeout_seconds: float = Field(default=60.0, gt=0)  # MOY_TTS_TIMEOUT_SECONDS


@dataclass(frozen=True, slots=True)
class TtsHealth:
    """What health says of the reading: its state and the parts missing.

    `missing` names the parts by their setting and never a path: all three
    for OFF, the lacking ones for NOT_READY, none for READY and FAILED.
    """

    state: TtsState
    missing: tuple[str, ...]
