"""The ingest package: a folder of one source turned into graph episodes, resumable and reconciled."""

from memory_of_you.ingest.catch_up import Run, Uncovered, split_chat
from memory_of_you.ingest.episodes import (
    TELEGRAM_ID,
    TELEGRAM_TITLE,
    CitedLine,
    EpisodeHeader,
    EpisodePlan,
    ParsedEpisode,
    parse_body,
    plan_chat,
)
from memory_of_you.ingest.journal import (
    IngestError,
    Journal,
    open_journal,
    read_journal,
)
from memory_of_you.ingest.runner import ChatProgress, IngestReport, run_ingest
from memory_of_you.ingest.settings import IngestSettings
from memory_of_you.ingest.sources import (
    KNOWN,
    TELEGRAM,
    Conversation,
    Source,
    find_source,
    journal_file_for,
    label_of,
)

__all__ = [
    "KNOWN",
    "TELEGRAM",
    "TELEGRAM_ID",
    "TELEGRAM_TITLE",
    "ChatProgress",
    "CitedLine",
    "Conversation",
    "EpisodeHeader",
    "EpisodePlan",
    "IngestError",
    "IngestReport",
    "IngestSettings",
    "Journal",
    "ParsedEpisode",
    "Run",
    "Source",
    "Uncovered",
    "find_source",
    "journal_file_for",
    "label_of",
    "open_journal",
    "parse_body",
    "plan_chat",
    "read_journal",
    "run_ingest",
    "split_chat",
]
