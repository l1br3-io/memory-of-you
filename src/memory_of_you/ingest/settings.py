"""The ingest settings: where the journal lives, the episode limits, and how often an episode is tried."""

from pathlib import Path

from memory_of_you.graph.settings import GraphSettings

JOURNAL_FILE_NAME = "ingest.db"


class IngestSettings(GraphSettings):
    journal_path: Path | None = None  # default: data_dir / "ingest.db"
    episode_max_messages: int = 20
    episode_max_chars: int = 4000
    episode_max_gap_hours: int = 24
    max_attempts: int = 3

    @property
    def journal_file(self) -> Path:
        """The file the journal lives in: the configured path, or ingest.db in the data directory."""
        if self.journal_path is not None:
            return self.journal_path
        return self.data_dir / JOURNAL_FILE_NAME
