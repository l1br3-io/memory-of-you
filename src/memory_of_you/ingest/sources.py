"""The source: the one small object a folder is read by, the sources this build knows, and the journal file of each. A real second source is a module of its own; the synthetic one lives under `tests/`."""

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

from memory_of_you.ingest.episodes import TELEGRAM_ID, TELEGRAM_TITLE
from memory_of_you.ingest.journal import export_fingerprint
from memory_of_you.ingest.settings import IngestSettings
from memory_of_you.telegram_export import Export, load_export

SOURCE_ID = re.compile(r"[a-z][a-z0-9_]{0,15}")
LINE_BREAKS = ("\n", "\r")


@runtime_checkable
class Conversation(Protocol):
    """What the pipeline reads of a conversation. Its kind is a `ChatKind` or a plain word, and is always read with `str()`."""

    id: int
    name: str | None
    kind: object


def telegram_instance(export_dir: Path, export: Export) -> str | None:
    """The account that made a Telegram export: the owner's id prefixed the way Telegram writes its senders, or `None` when the export does not say. The id is never printed."""
    return None if export.owner_id is None else f"user{export.owner_id}"


@dataclass(frozen=True, slots=True)
class Source:
    """A source: an id that never changes once anything carries it, what a person reads, the title its episodes' headers begin with, a folder read into the canonical stream, what ties a journal to one folder, and the account that made an export, or that it has none."""

    id: str
    label: str
    title: str
    read: Callable[[Path], Export]
    fingerprint: Callable[[Path, Export], str]
    instance: Callable[[Path, Export], str | None] | None = None

    def __post_init__(self) -> None:
        # A source is the project's own code, so a bad one is refused as it is built.
        if SOURCE_ID.fullmatch(self.id) is None:
            raise ValueError(
                "A source id is a lowercase letter, then up to 15 lowercase letters,"
                " digits or underscores"
            )
        for name, text in (("title", self.title), ("label", self.label)):
            if not text or any(mark in text for mark in LINE_BREAKS):
                raise ValueError(f"A source's {name} is a non-empty line")
        # The titled header is read back by the space before its id and by the first
        # ": " after it, so a title holds no ": " of its own and no space at an edge.
        if self.title != self.title.strip() or ": " in self.title:
            raise ValueError(
                "A source's title neither starts nor ends with a space and holds no"
                ' ": "'
            )


TELEGRAM = Source(
    TELEGRAM_ID,
    "Telegram",
    TELEGRAM_TITLE,
    load_export,
    export_fingerprint,
    instance=telegram_instance,
)
# What the command line accepts. After this module it holds Telegram alone.
KNOWN: tuple[Source, ...] = (TELEGRAM,)


def find_source(source_id: str, known: Sequence[Source] = KNOWN) -> Source | None:
    """The source whose id is `source_id`, or `None` when `known` holds none."""
    return next((source for source in known if source.id == source_id), None)


def label_of(source_id: str, known: Sequence[Source] = KNOWN) -> str:
    """What a person reads for `source_id`: its source's label, or the id itself when `known` holds none, so a newer build's source still shows."""
    source = find_source(source_id, known)
    return source_id if source is None else source.label


def journal_file_for(settings: IngestSettings, source_id: str = TELEGRAM_ID) -> Path:
    """The journal file of `source_id`: the configured path when one is set, else `ingest.db` in the data directory for Telegram and `ingest-<source id>.db` for any other."""
    if settings.journal_path is not None or source_id == TELEGRAM_ID:
        return settings.journal_file
    return settings.data_dir / f"ingest-{source_id}.db"
