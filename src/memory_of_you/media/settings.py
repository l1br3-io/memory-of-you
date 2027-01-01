"""The media settings: the decoder program, the vision model, and the cap on one voice note."""

from pydantic import Field

from memory_of_you.speech.settings import SpeechSettings


class MediaSettings(SpeechSettings):
    """What the media step needs beyond speech: the owner's `ffmpeg`, a vision model named by the owner, and the seconds one note's transcript may cover.

    The program is a setting, never a download, and the vision model is
    opt-in: empty, no photo is described.
    """

    media_ffmpeg: str = "ffmpeg"  # MOY_MEDIA_FFMPEG
    media_vision_model: str = ""  # MOY_MEDIA_VISION_MODEL
    media_voice_max_seconds: int = Field(
        default=600, ge=1
    )  # MOY_MEDIA_VOICE_MAX_SECONDS
