"""The manifest of a backup, and the vocabulary the package shares: the error, the codes, the names a copy and a restore both speak."""

import json
import os
import platform
from datetime import UTC, datetime
from importlib.metadata import version as package_version
from pathlib import Path
from typing import NamedTuple

from memory_of_you.errors import MoyError

BACKUP_FORMAT = 1
MANIFEST_NAME = "manifest.json"
PARTIAL_SUFFIX = ".partial"
CHECK_DIRECTORY = ".check"  # inside the partial directory, removed after

NOTHING_TO_COPY = "BACKUP_NOTHING_TO_COPY"
SOURCE_OUTSIDE = "BACKUP_SOURCE_OUTSIDE"
UNSAFE_ENTRY = "BACKUP_UNSAFE_ENTRY"
DESTINATION = "BACKUP_DESTINATION"
NO_SPACE = "BACKUP_NO_SPACE"
CHANGED = "BACKUP_CHANGED"
VERIFY_FAILED = "BACKUP_VERIFY_FAILED"
IO = "BACKUP_IO"
RESTORE_MANIFEST = "RESTORE_MANIFEST"
RESTORE_FILE = "RESTORE_FILE"
RESTORE_DESTINATION = "RESTORE_DESTINATION"
RESTORE_NO_SPACE = "RESTORE_NO_SPACE"
RESTORE_VERIFY_FAILED = "RESTORE_VERIFY_FAILED"
RESTORE_IO = "RESTORE_IO"

# The codes a run that began refuses its own result with; the rest could not begin.
BEGAN = (CHANGED, VERIFY_FAILED, IO, RESTORE_VERIFY_FAILED, RESTORE_IO)


class BackupError(MoyError):
    """A refusal or a failure of the backup or the restore: a stable code, a safe message, a hint."""


class SourceFile(NamedTuple):
    """One regular file of the listing: its path relative to the data directory, and its size."""

    path: str
    bytes: int


class BackupReport(NamedTuple):
    """What a made backup reports: the counts, the bytes, and the path the owner gave."""

    files: int
    episodes: int
    bytes: int
    destination: Path


class RestoreReport(NamedTuple):
    """What a restore reports: the counts, the episodes, and the path it wrote."""

    files: int
    episodes: int
    destination: Path


def write_manifest(
    partial: Path,
    destination: Path,
    listing: list[SourceFile],
    digests: dict[str, str],
    episodes: int,
    graph_relative: str,
    journal_relative: str | None,
) -> BackupReport:
    """Write the manifest into the partial directory, then rename it to the destination.

    The manifest is written last, with mode `0o600`, and synced; the rename
    stays inside one parent, so it stays on one filesystem.
    """
    files = [
        {"path": entry.path, "bytes": entry.bytes, "sha256": digests[entry.path]}
        for entry in sorted(listing, key=lambda entry: entry.path)
    ]
    manifest = {
        "format": BACKUP_FORMAT,
        "made": datetime.now(UTC).isoformat(),
        "versions": _versions(),
        "episodes": episodes,
        "graph": graph_relative,
        "journal": journal_relative,
        "files": files,
    }
    target = partial / MANIFEST_NAME
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.rename(partial, destination)
    return BackupReport(
        len(files),
        episodes,
        sum(entry.bytes for entry in listing),
        destination,
    )


def _versions() -> dict[str, str]:
    """The four versions a restore is told: the project, the engine, the library and the interpreter."""
    return {
        "memory-of-you": package_version("memory-of-you"),
        "relate-db": package_version("relate-db"),
        "graphiti-core": package_version("graphiti-core"),
        "python": platform.python_version(),
    }
