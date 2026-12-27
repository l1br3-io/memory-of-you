"""The sources and the destination of a backup: what must not be backed up is refused before anything is read, and a refusal leaves nothing behind."""

import os
import shutil
from pathlib import Path
from typing import NamedTuple

from memory_of_you.errors import MoyError
from memory_of_you.ingest import IngestSettings

BACKUP_FORMAT = 1
MANIFEST_NAME = "manifest.json"
PARTIAL_SUFFIX = ".partial"
EXCLUDED_PATHS = ("api-token",)  # relative to the data directory
SPACE_MARGIN_BYTES = 1 << 20

# The codes of the Contract; this task refuses only, so it raises these and
# nothing else. CHANGED, VERIFY_FAILED and IO arrive with the passes.
NOTHING_TO_COPY = "BACKUP_NOTHING_TO_COPY"
SOURCE_OUTSIDE = "BACKUP_SOURCE_OUTSIDE"
UNSAFE_ENTRY = "BACKUP_UNSAFE_ENTRY"
DESTINATION = "BACKUP_DESTINATION"
NO_SPACE = "BACKUP_NO_SPACE"


class BackupError(MoyError):
    """A refusal or a failure of the backup: a stable code, a safe message, a hint."""


class SourceFile(NamedTuple):
    """One regular file of the listing: its path relative to the data directory, and its size."""

    path: str
    bytes: int


def make_backup(settings: IngestSettings, destination: Path) -> None:
    """Check the sources and the destination first, and refuse before anything is read.

    The copy pass, the passes after it and the report are the next tasks; a run
    that passes every check reaches only this task's edge.
    """
    listing = list_sources(settings)
    _destination(settings, destination)
    _space(destination, listing)
    raise NotImplementedError("the copy pass is the next task")


def list_sources(settings: IngestSettings) -> list[SourceFile]:
    """Every regular file of the data directory, by relative path with its size, sorted.

    The walk follows no links: a symbolic link, a socket, a FIFO or a device
    refuses the backup. `api-token` at the top is skipped, and a file named
    `manifest.json` at the top refuses, because the backup writes its own
    manifest under that name. No byte of any file is read.
    """
    data = settings.data_dir
    if not data.is_dir():
        raise BackupError(
            NOTHING_TO_COPY,
            f"The data directory {data} does not exist",
            "Start `just serve` once, or point MOY_DATA_DIR at the data directory",
        )
    graph = settings.graph_file
    if not graph.is_file():
        raise BackupError(
            NOTHING_TO_COPY,
            f"The graph file {graph.name} does not exist in the data directory",
            "Start `just serve` once, so the graph exists",
        )
    for name, path in (
        ("the graph file", graph),
        ("the journal file", settings.journal_file),
    ):
        if not path.resolve().is_relative_to(data.resolve()):
            raise BackupError(
                SOURCE_OUTSIDE,
                f"{name} lies outside the data directory",
                "Point MOY_GRAPH_PATH and MOY_JOURNAL_PATH inside the data directory",
            )
    listing: list[SourceFile] = []
    _walk(data, data, listing)
    return sorted(listing, key=lambda entry: entry.path)


def _walk(data: Path, current: Path, listing: list[SourceFile]) -> None:
    """One level of the source walk: refusals first, regular files into the listing."""
    for entry in sorted(current.iterdir(), key=lambda path: path.name):
        relative = entry.relative_to(data).as_posix()
        if relative in EXCLUDED_PATHS:
            continue
        if entry.is_symlink():
            raise BackupError(
                UNSAFE_ENTRY,
                f"{relative} is a symbolic link, and a backup refuses it",
                f"Remove or replace {relative}, then run the backup again",
            )
        if entry.is_dir():
            _walk(data, entry, listing)
            continue
        if not entry.is_file():
            raise BackupError(
                UNSAFE_ENTRY,
                f"{relative} is {(_kind(entry))}, and a backup refuses it",
                f"Remove or replace {relative}, then run the backup again",
            )
        if entry.name == MANIFEST_NAME and entry.parent == data:
            raise BackupError(
                UNSAFE_ENTRY,
                f"{MANIFEST_NAME} is reserved by the backup at the top of the data directory",
                f"Remove or rename {MANIFEST_NAME} in the data directory; a backup writes its own manifest",
            )
        listing.append(SourceFile(relative, entry.stat().st_size))


def _kind(entry: Path) -> str:
    """The entry's own kind, named for the refusal: never its content."""
    if entry.is_fifo():
        return "a named pipe"
    if entry.is_socket():
        return "a socket"
    if entry.is_char_device():
        return "a character device"
    if entry.is_block_device():
        return "a block device"
    return "neither a regular file nor a directory"


def _destination(settings: IngestSettings, destination: Path) -> None:
    """The destination is refused in any form that could make the run write where it must not."""
    if os.path.lexists(destination):
        raise BackupError(
            DESTINATION,
            f"The destination {destination} exists already",
            "Choose a name no file, directory or link holds yet",
        )
    resolved = destination.resolve()
    if not resolved.parent.is_dir():
        raise BackupError(
            DESTINATION,
            f"The destination's parent {resolved.parent} does not exist",
            "Make the parent directory, or choose a destination whose parent exists",
        )
    data = settings.data_dir.resolve()
    if resolved.is_relative_to(data) or data.is_relative_to(resolved):
        raise BackupError(
            DESTINATION,
            "The destination holds the data directory, lies inside it, or is it",
            "Choose a destination outside the data directory",
        )
    for ancestor in (resolved.parent, *resolved.parent.parents):
        if os.path.lexists(ancestor / ".git"):
            raise BackupError(
                DESTINATION,
                f"A .git entry sits at or above the destination's parent ({ancestor})",
                "Choose a destination outside any repository",
            )
    partial = destination.with_name(destination.name + PARTIAL_SUFFIX)
    if os.path.lexists(partial):
        raise BackupError(
            DESTINATION,
            f"A leftover {partial.name} from an earlier run is beside the destination",
            "Remove it or choose another destination; this run did not touch it",
        )


def _space(destination: Path, listing: list[SourceFile]) -> None:
    """The listing's total plus the margin must fit at the destination's parent."""
    required = sum(entry.bytes for entry in listing) + SPACE_MARGIN_BYTES
    free = shutil.disk_usage(destination.parent).free
    if free < required:
        raise BackupError(
            NO_SPACE,
            f"The destination needs {required} bytes free, and {free} are",
            "Free space at the destination, or choose another",
        )
