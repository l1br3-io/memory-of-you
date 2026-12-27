"""The manifest of a backup, and the vocabulary the package shares: the error, the codes, the names a copy and a restore both speak."""

import hashlib
import json
import os
import platform
import re
from datetime import UTC, datetime
from importlib.metadata import version as package_version
from pathlib import Path
from typing import NamedTuple

from memory_of_you.errors import MoyError

BACKUP_FORMAT = 1
MANIFEST_NAME = "manifest.json"
PARTIAL_SUFFIX = ".partial"
CHECK_DIRECTORY = ".check"  # inside the partial directory, removed after
CHUNK_BYTES = 1 << 20
SPACE_MARGIN_BYTES = 1 << 20
VERSION_NAMES = ("memory-of-you", "relate-db", "graphiti-core", "python")
DIGEST = re.compile(r"^[0-9a-f]{64}$")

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

# The keys of the Contract's shape, with the kinds of their values.
SHAPE = (
    ("format", int),
    ("made", str),
    ("versions", dict),
    ("episodes", int),
    ("graph", (str, type(None))),
    ("journal", (str, type(None))),
    ("files", list),
)


class BackupError(MoyError):
    """A refusal or a failure of the backup or the restore: a stable code, a safe message, a hint."""


class SourceFile(NamedTuple):
    """One regular file of the listing: its path relative to the data directory, and its size."""

    path: str
    bytes: int


class ManifestFile(NamedTuple):
    """One file of the manifest: its relative path, its size, and its SHA-256."""

    path: str
    bytes: int
    sha256: str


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


def read_manifest(backup_dir: Path) -> dict:
    """The manifest read as the data it is: present, JSON, the Contract's object, of the format this code reads.

    Nothing in it is carried out; what a path names is only ever named.
    """
    try:
        text = (backup_dir / MANIFEST_NAME).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise BackupError(
            RESTORE_MANIFEST,
            f"The manifest {MANIFEST_NAME} is missing from {backup_dir}",
            "Point `moy-restore` at a directory a backup made",
        ) from None
    try:
        manifest = json.loads(text)
    except json.JSONDecodeError:
        raise BackupError(
            RESTORE_MANIFEST,
            "The manifest is not JSON",
            "Point `moy-restore` at a directory a backup made",
        ) from None
    if not isinstance(manifest, dict):
        raise BackupError(
            RESTORE_MANIFEST,
            "The manifest is not the shape the Contract names",
            "Point `moy-restore` at a directory a backup made",
        )
    for name, kinds in SHAPE:
        if not isinstance(manifest.get(name), kinds):
            raise BackupError(
                RESTORE_MANIFEST,
                f"The manifest's {name} is not what the Contract's shape names",
                "Point `moy-restore` at a directory a backup made",
            )
    if any(
        not isinstance(manifest["versions"].get(name), str) for name in VERSION_NAMES
    ):
        raise BackupError(
            RESTORE_MANIFEST,
            "The manifest's versions do not name the four a restore is told",
            "Point `moy-restore` at a directory a backup made",
        )
    for entry in manifest["files"]:
        if not _entry_shaped(entry):
            raise BackupError(
                RESTORE_MANIFEST,
                "A file of the manifest is not the shape the Contract names",
                "Point `moy-restore` at a directory a backup made",
            )
    if manifest["format"] != BACKUP_FORMAT:
        raise BackupError(
            RESTORE_MANIFEST,
            f"The manifest is of format {manifest['format']}, and this code reads format {BACKUP_FORMAT}",
            "Make the backup again, or read it with the code that made it",
        )
    return manifest


def _entry_shaped(entry) -> bool:
    """Whether one `files` entry is a path, a size and a lowercase SHA-256."""
    return (
        isinstance(entry, dict)
        and isinstance(entry.get("path"), str)
        and isinstance(entry.get("bytes"), int)
        and not isinstance(entry.get("bytes"), bool)
        and entry["bytes"] >= 0
        and isinstance(entry.get("sha256"), str)
        and DIGEST.match(entry["sha256"]) is not None
    )


def checked_files(backup_dir: Path, manifest: dict) -> list[ManifestFile]:
    """Every path rule first, then every file: regular, inside the backup, of the recorded size and digest.

    A path is relative, uses `/`, holds no empty segment and no `..` segment,
    is unique, and is not the manifest's own name; `graph` and `journal` name
    entries of `files`.
    """
    files = manifest["files"]
    rows: list[ManifestFile] = []
    named: set[str] = set()
    for entry in files:
        path = entry["path"]
        if path.startswith("/"):
            raise BackupError(
                RESTORE_FILE,
                f"{path} is absolute",
                "The manifest does not describe the backup it travelled with",
            )
        if any(segment in ("", ".", "..") for segment in path.split("/")):
            raise BackupError(
                RESTORE_FILE,
                f"{path} holds an empty segment or a .. segment",
                "The manifest does not describe the backup it travelled with",
            )
        if path == MANIFEST_NAME:
            raise BackupError(
                RESTORE_FILE,
                f"{MANIFEST_NAME} is reserved by the backup",
                "The manifest does not describe the backup it travelled with",
            )
        if path in named:
            raise BackupError(
                RESTORE_FILE,
                f"{path} is named twice",
                "The manifest does not describe the backup it travelled with",
            )
        named.add(path)
        rows.append(ManifestFile(path, entry["bytes"], entry["sha256"]))
    for role in ("graph", "journal"):
        if manifest[role] is not None and manifest[role] not in named:
            raise BackupError(
                RESTORE_MANIFEST,
                f"The manifest's {role} is not among its files",
                "The manifest does not describe the backup it travelled with",
            )
    for row in rows:
        file = backup_dir / row.path
        if file.is_symlink() or not file.is_file():
            raise BackupError(
                RESTORE_FILE,
                f"{row.path} is missing from the backup, or is not a regular file",
                "Check the backup, or make a new one",
            )
        if not file.resolve().is_relative_to(backup_dir.resolve()):
            raise BackupError(
                RESTORE_FILE,
                f"{row.path} resolves outside the backup",
                "Check the backup, or make a new one",
            )
        if file.stat().st_size != row.bytes:
            raise BackupError(
                RESTORE_FILE,
                f"{row.path} does not hold the recorded size",
                "Check the backup, or make a new one",
            )
        with file.open("rb") as handle:
            if hashlib.file_digest(handle, "sha256").hexdigest() != row.sha256:
                raise BackupError(
                    RESTORE_FILE,
                    f"{row.path} does not hold the recorded digest",
                    "Check the backup, or make a new one",
                )
    return rows


def _versions() -> dict[str, str]:
    """The four versions a restore is told: the project, the engine, the library and the interpreter."""
    return {
        "memory-of-you": package_version("memory-of-you"),
        "relate-db": package_version("relate-db"),
        "graphiti-core": package_version("graphiti-core"),
        "python": platform.python_version(),
    }
