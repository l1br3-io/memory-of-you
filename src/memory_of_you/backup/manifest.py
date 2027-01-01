"""The manifest of a backup, and the vocabulary the package shares: the error, the codes, the names a copy and a restore both speak."""

import errno
import hashlib
import json
import os
import platform
import re
from contextlib import contextmanager
from datetime import UTC, datetime
from importlib.metadata import version as package_version
from pathlib import Path
from typing import NamedTuple

from memory_of_you.errors import MoyError

BACKUP_FORMAT = 1
MANIFEST_NAME = "manifest.json"
PARTIAL_SUFFIX = ".partial"
CHECK_PREFIX = (
    ".check-"  # the journal check's directory: this and the characters the run draws
)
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

# The codes of the pre-flights. One of their rules that trips during a run
# means the sources changed under the copy.
PRE_FLIGHT = (
    NOTHING_TO_COPY,
    SOURCE_OUTSIDE,
    UNSAFE_ENTRY,
    DESTINATION,
    NO_SPACE,
    RESTORE_MANIFEST,
    RESTORE_FILE,
    RESTORE_DESTINATION,
    RESTORE_NO_SPACE,
)

# The hint of every refusal that means a source moved while it was read.
STABILITY_HINT = "Stop `just serve` and `just ingest`, then run the backup again"

# The keys of the Contract's shape, with the kinds of their values. A backup
# always has a graph; its journal is optional.
SHAPE = (
    ("format", int),
    ("made", str),
    ("versions", dict),
    ("episodes", int),
    ("graph", str),
    ("journal", (str, type(None))),
    ("files", list),
)

# The keys whose value is a count: an `int`, which a `bool` passes as, and
# never below zero.
COUNTS = ("format", "episodes")


class BackupError(MoyError):
    """A refusal or a failure of the backup or the restore: a stable code, a safe message, a hint, and whether the run had made its partial directory when it was raised."""

    def __init__(self, code: str, message: str, hint: str = "", *, began: bool = False):
        super().__init__(code, message, hint)
        self.began = began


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
    journals: list[str] | None = None,
) -> BackupReport:
    """Write the manifest into the partial directory, then give the partial directory its name, durably.

    The manifest is written last, with mode `0o600`, and synced; then every
    directory is synced and the partial directory is renamed to the
    destination, inside one parent, so it stays on one filesystem.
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
        "journals": sorted(journals or []),
        "files": files,
    }
    target = partial / MANIFEST_NAME
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    name_in_place(partial, destination, code=IO, command="backup")
    return BackupReport(
        len(files),
        episodes,
        sum(entry.bytes for entry in listing),
        destination,
    )


def name_in_place(partial: Path, destination: Path, *, code: str, command: str) -> None:
    """Make what the run made durable, give it its name, then make the name durable.

    Every directory under the partial directory is synced, deepest first, and
    then the partial directory itself, so that what each directory holds is on
    disk before the entry that names it. After the rename, the destination's
    parent is synced, so that the name itself is on disk. A parent that cannot
    be synced has the name taken off again, and the run's edge removes the
    partial directory as after any failure: nothing is left that a later run
    would take for a backup.
    """
    directories = sorted(
        (Path(root) for root, _, _ in os.walk(partial, onerror=_unreadable)),
        key=lambda directory: (
            -len(directory.relative_to(partial).parts),
            directory.as_posix(),
        ),
    )
    for directory in directories:
        if directory == partial:
            named = f"The partial directory {partial.name}"
        else:
            named = directory.relative_to(partial).as_posix()
        _sync_directory(directory, named, code, command)
    os.rename(partial, destination)
    try:
        _sync_directory(destination.parent, "The destination's parent", code, command)
    except BackupError:
        try:
            os.rename(destination, partial)
        except OSError:
            raise BackupError(
                code,
                f"{destination.name} was named, its name could not be made on disk, "
                f"and it could not be taken off again: {destination.name} is left in "
                "place, and is not a backup",
                f"Remove {destination.name} by hand, then run the {command} again",
                began=True,
            ) from None
        raise


def _unreadable(failure: OSError) -> None:
    """`os.walk` hands a directory it could not read to this, and goes on when it returns: a directory left unsynced is not the run's to pass over."""
    raise failure


def _sync_directory(directory: Path, named: str, code: str, command: str) -> None:
    """Open a directory and sync it, so that what it holds is on disk; a failure names it and the system's reason."""
    try:
        descriptor = os.open(directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    except OSError as failure:
        reason = failure.strerror or "a reason the system did not name"
        raise BackupError(
            code,
            f"{named} could not be synced: {reason}",
            io_hint(failure, command),
            began=True,
        ) from None


def read_manifest(backup_dir: Path) -> dict:
    """The manifest read as the data it is: present, JSON, the Contract's object, of the format this code reads.

    Nothing in it is carried out; what a path names is only ever named.
    Whatever it holds is refused, never crashed on: a number too long or a
    nest too deep for the parser is not JSON, a count is no `bool`, and a
    graph is always named.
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
    except (ValueError, RecursionError):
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
    # `journals` is absent from a manifest written before Task 9: it is read
    # as `[]`, and a manifest that carries it wrongly is refused.
    if "journals" in manifest and not (
        isinstance(manifest["journals"], list)
        and all(isinstance(path, str) for path in manifest["journals"])
    ):
        raise BackupError(
            RESTORE_MANIFEST,
            "The manifest's journals is not what the Contract's shape names",
            "Point `moy-restore` at a directory a backup made",
        )
    manifest.setdefault("journals", [])
    for name, kinds in SHAPE:
        if not isinstance(manifest.get(name), kinds):
            raise BackupError(
                RESTORE_MANIFEST,
                f"The manifest's {name} is not what the Contract's shape names",
                "Point `moy-restore` at a directory a backup made",
            )
    for name in COUNTS:
        if isinstance(manifest[name], bool) or manifest[name] < 0:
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
    for journal in manifest["journals"]:
        if journal not in named:
            raise BackupError(
                RESTORE_MANIFEST,
                "A journal of the manifest's journals is not among its files",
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


@contextmanager
def writing(path: Path):
    """Name the file in a failure the system leaves unnamed: a write that runs out of space names none."""
    try:
        yield
    except OSError as failure:
        if failure.filename is None:
            failure.filename = str(path)
        raise


def io_message(
    failure: OSError,
    *,
    source: Path,
    partial: Path | None,
    doing: str,
    what: str,
) -> str:
    """What an I/O failure says: the file by relative path and the system's reason, never `str(error)`.

    A path under the sources could not be read, a path under the partial
    directory could not be written or read back, and a failure that names no
    path says what the run was doing.
    """
    reason = failure.strerror or "a reason the system did not name"
    if failure.filename is not None:
        file = Path(os.path.abspath(os.fsdecode(failure.filename)))
        root = Path(os.path.abspath(source))
        if file.is_relative_to(root):
            return f"{file.relative_to(root).as_posix()} could not be read: {reason}"
        if partial is not None:
            root = Path(os.path.abspath(partial))
            if file == root:
                return (
                    f"The partial directory {partial.name} could not be renamed "
                    f"into place: {reason}"
                )
            if file.is_relative_to(root):
                return (
                    f"{file.relative_to(root).as_posix()} could not be written or "
                    f"read back: {reason}"
                )
    return f"{what} could not go on while {doing}: {reason}"


def io_hint(failure: OSError, command: str) -> str:
    """What to do about an I/O failure: free the space when the disk is full, otherwise run again and look at what was named."""
    if failure.errno in (errno.ENOSPC, errno.EDQUOT):
        return f"Free space at the destination, then run the {command} again"
    return (
        f"Run the {command} again; if it fails the same way, look at what the "
        "message names"
    )


def escaped(text: str) -> str:
    """A text with every character that is not printable in its escaped form, `\\xNN`, `\\uNNNN`, or `\\UNNNNNNNN` above four hexadecimal digits, so that no string of a manifest or of a path reaches the terminal as an instruction."""
    printed: list[str] = []
    for character in text:
        if character.isprintable():
            printed.append(character)
            continue
        point = ord(character)
        if point < 0x100:
            printed.append(f"\\x{point:02x}")
        elif point < 0x10000:
            printed.append(f"\\u{point:04x}")
        else:
            printed.append(f"\\U{point:08x}")
    return "".join(printed)


def refusal_of(
    failure: BaseException,
    *,
    began: bool,
    source: Path,
    partial: Path | None,
    doing: str,
    code: str,
    command: str,
) -> BaseException:
    """The refusal a run raises for whatever crossed its edge: a code the tables have a row for goes on as it was, with the run's state, and the rest is said without a word of its text.

    `SystemExit` and `GeneratorExit` come back as they are, to be raised again.
    """
    if isinstance(failure, (SystemExit, GeneratorExit)):
        return failure
    if isinstance(failure, BackupError):
        if not began:
            return failure
        if failure.code in PRE_FLIGHT:
            return BackupError(
                CHANGED,
                f"The data directory changed while it was copied: {failure.message}",
                STABILITY_HINT,
                began=True,
            )
        return BackupError(failure.code, failure.message, failure.hint, began=True)
    if isinstance(failure, OSError):
        return BackupError(
            code,
            io_message(
                failure,
                source=source,
                partial=partial,
                doing=doing,
                what=f"The {command}",
            ),
            io_hint(failure, command),
            began=began,
        )
    if isinstance(failure, KeyboardInterrupt):
        if began:
            return BackupError(
                code,
                "Interrupted, and nothing is left behind",
                f"Run the {command} again",
                began=True,
            )
        return BackupError(
            code, "Interrupted before anything was written", f"Run the {command} again"
        )
    return BackupError(
        code,
        f"An unexpected error ({type(failure).__name__}) stopped the {command}",
        f"Run the {command} again; if it stops the same way, the class name is "
        "what to report",
        began=began,
    )


def _versions() -> dict[str, str]:
    """The four versions a restore is told: the project, the engine, the library and the interpreter."""
    return {
        "memory-of-you": package_version("memory-of-you"),
        "relate-db": package_version("relate-db"),
        "graphiti-core": package_version("graphiti-core"),
        "python": platform.python_version(),
    }
