"""The media package: the content behind a Telegram export's placeholders, read under the export folder and never logged (SPEC-telegram-media.md).

`MEDIA_READER_VERSION` is raised by hand whenever a reading changes what a
line holds; it enters the cache's key, so a changed reading reads again.
`MediaError` stops a run; `Left` is a medium not read, which is data.
"""

MEDIA_READER_VERSION = "1"

from memory_of_you.errors import MoyError
from memory_of_you.media.settings import MediaSettings


class MediaError(MoyError):
    """A failure that stops the run before anything reaches the graph or the journal: `MEDIA_DECODER_MISSING`, `MEDIA_ENGINE_FAILED`, `MEDIA_CACHE_UNAVAILABLE` or `MEDIA_ID_CLASH`."""


class Left(Exception):
    """A medium this run does not read, and why: `reason` is one of the names of Behaviour 22."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


__all__ = [
    "MEDIA_READER_VERSION",
    "Left",
    "MediaError",
    "MediaSettings",
]
