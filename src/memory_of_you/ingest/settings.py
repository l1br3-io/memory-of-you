"""The ingest settings: where the journal lives, the episode limits, the caps of a folder of files, and how often an episode is tried. Media and speech come along as bases, since a run reads them."""

import codecs
from pathlib import Path

from pydantic import field_validator

from memory_of_you.graph.settings import GraphSettings
from memory_of_you.media.settings import MediaSettings

JOURNAL_FILE_NAME = "ingest.db"


class IngestSettings(MediaSettings, GraphSettings):
    journal_path: Path | None = None  # default: data_dir / "ingest.db"
    episode_max_messages: int = 20
    episode_max_chars: int = 4000
    episode_max_gap_hours: int = 24
    max_attempts: int = 3
    files_max_bytes: int = 33_554_432
    files_max_total_bytes: int = 134_217_728
    files_encoding: str | None = None  # None, or a codec the registry knows

    @field_validator("files_encoding")
    @classmethod
    def _a_codec_the_registry_knows(cls, value: str | None) -> str | None:
        """A codec `codecs.lookup` does not know cannot be taken; its name is checked here, and travels nowhere."""
        if value is not None:
            try:
                codecs.lookup(value)
            except LookupError:
                raise ValueError(
                    "A files encoding is a codec the Python registry knows"
                ) from None
        return value

    @property
    def journal_file(self) -> Path:
        """The file the journal lives in: the configured path, or ingest.db in the data directory."""
        if self.journal_path is not None:
            return self.journal_path
        return self.data_dir / JOURNAL_FILE_NAME
