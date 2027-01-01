"""The sources this build knows. The type a source is, and the helpers around it, live in `source.py`, so a real source can import the type without this registry (SPEC-local-files.md, Task 2)."""

from pathlib import Path

from memory_of_you.files.fingerprint import folder_fingerprint
from memory_of_you.files.folder import read_folder
from memory_of_you.ingest.episodes import TELEGRAM_ID, TELEGRAM_TITLE
from memory_of_you.ingest.journal import export_fingerprint
from memory_of_you.ingest.settings import IngestSettings
from memory_of_you.ingest.source import Account, Reading, Source
from memory_of_you.media.reader import MediaReader
from memory_of_you.telegram_export import Export, load_export


def read_export(folder: Path, settings: IngestSettings) -> Reading:
    """Telegram's folder as a reading: the export, and an empty account, since Telegram places every message it parses."""
    return Reading(load_export(folder), Account(), ())


def telegram_instance(export_dir: Path, export: Export) -> str | None:
    """The account that made a Telegram export: the owner's id prefixed the way Telegram writes its senders, or `None` when the export does not say. The id is never printed."""
    return None if export.owner_id is None else f"user{export.owner_id}"


def reading_fingerprint(folder: Path, reading: Reading) -> str:
    """What ties a journal to one Telegram folder: the export's fingerprint, the string it has always been, taken from the reading."""
    return export_fingerprint(folder, reading.export)


TELEGRAM = Source(
    TELEGRAM_ID,
    "Telegram",
    TELEGRAM_TITLE,
    read_export,
    reading_fingerprint,
    instance=telegram_instance,
    media=MediaReader(),
)
# The source the files module adds, of form document (decision 12).
FILES = Source(
    "files", "Files", "File", read_folder, folder_fingerprint, form="document"
)
# What the command line accepts: Telegram, and the folder of files the files
# module reads.
KNOWN: tuple[Source, ...] = (TELEGRAM, FILES)
