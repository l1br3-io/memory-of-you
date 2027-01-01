"""The type a source is, on a leaf of its own: a real source imports this module, never the registry that holds the sources (SPEC-local-files.md, Tasks 2 and 3)."""

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from memory_of_you.ingest.episodes import TELEGRAM_ID
from memory_of_you.ingest.settings import IngestSettings

if TYPE_CHECKING:
    # The canonical stream every source reads into, and the media step a
    # source may carry; named for the annotations alone, so the leaf imports
    # nothing of them while the program runs.
    from memory_of_you.media.reader import MediaReader
    from memory_of_you.telegram_export import Export

SOURCE_ID = re.compile(r"[a-z][a-z0-9_]{0,15}")
LINE_BREAKS = ("\n", "\r")


@dataclass(frozen=True, slots=True)
class Characters:
    """Every character of a text, counted once: placed in a piece, a separator, or whitespace."""

    placed: int = 0
    whitespace: int = 0
    separators: int = 0


@dataclass(frozen=True, slots=True)
class Account:
    """What a reading did not place: the entries skipped, by reason; the characters; the parts not read, by name; and the parser's notes. Telegram's is empty."""

    skipped: tuple[tuple[str, int], ...] = ()
    characters: Characters = Characters()
    not_placed: tuple[tuple[str, int], ...] = ()
    parts_not_read: tuple[tuple[str, int], ...] = ()
    notes: int = 0


@dataclass(frozen=True, slots=True)
class Reading:
    """What reading a folder gave: the canonical stream, the account of what was not placed, and what it was read with."""

    export: "Export"
    account: Account
    read_with: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Source:
    """A source: an id that never changes once anything carries it, what a person reads, the title its episodes' headers begin with, a form that says whether its episodes are conversations or documents, a folder read into a reading, what ties a journal to one folder, the account that made an export, or that it has none, and the step that reads a medium behind a placeholder, or none."""

    id: str
    label: str
    title: str
    read: Callable[[Path, IngestSettings], "Reading"]
    fingerprint: Callable[[Path, "Reading"], str]
    form: str = "conversation"
    instance: Callable[[Path, "Export"], str | None] | None = None
    media: "MediaReader | None" = None  # the step a source with media has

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
        if self.form not in ("conversation", "document"):
            raise ValueError("A source's form is conversation or document")


def find_source(source_id: str, known: Sequence["Source"]) -> "Source | None":
    """The source whose id is `source_id`, or `None` when `known` holds none."""
    return next((source for source in known if source.id == source_id), None)


def label_of(source_id: str, known: Sequence["Source"]) -> str:
    """What a person reads for `source_id`: its source's label, or the id itself when `known` holds none, so a newer build's source still shows."""
    source = find_source(source_id, known)
    return source_id if source is None else source.label


def journal_file_for(settings: IngestSettings, source_id: str = TELEGRAM_ID) -> Path:
    """The journal file of `source_id`: the configured path when one is set, else `ingest.db` in the data directory for Telegram and `ingest-<source id>.db` for any other."""
    if settings.journal_path is not None or source_id == "telegram":
        return settings.journal_file
    return settings.data_dir / f"ingest-{source_id}.db"
