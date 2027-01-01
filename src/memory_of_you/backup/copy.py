"""A backup: the sources and the destination are refused before anything is read, the copy is read again and read back, and the engine and the journal verify it before it is named."""

import hashlib
import os
import shutil
import sys
from pathlib import Path

from memory_of_you.backup.manifest import (
    CHANGED,
    CHUNK_BYTES,
    DESTINATION,
    IO,
    MANIFEST_NAME,
    NO_SPACE,
    NOTHING_TO_COPY,
    PARTIAL_SUFFIX,
    SOURCE_OUTSIDE,
    SPACE_MARGIN_BYTES,
    STABILITY_HINT,
    UNSAFE_ENTRY,
    VERIFY_FAILED,
    BackupError,
    BackupReport,
    SourceFile,
    escaped,
    refusal_of,
    write_manifest,
)
from memory_of_you.backup.verify import (
    engine_pass,
    journal_pass,
    second_copy_bytes,
)
from memory_of_you.ingest import IngestSettings

# Relative to the data directory: the caller token, a door, and the cloud
# key, money.
EXCLUDED_PATHS = ("api-token", "cloud-llm-key")

# The name a journal of another source takes at the top of the data
# directory, as `journal_file_for` names it: `ingest-<source id>.db`.
JOURNAL_PREFIX = "ingest-"
JOURNAL_SUFFIX = ".db"


def make_backup(settings: IngestSettings, destination: Path) -> BackupReport:
    """Check the sources and the destination first, then copy, and name the copy a backup only after every pass has verified it.

    Whatever is raised inside the run, an interrupt included, the partial
    directory is removed first and the run refuses in the envelope. Nothing
    that existed before the run is written or removed.
    """
    partial = None
    begun = False
    doing = "listing the sources"
    try:
        listing = list_sources(settings)
        graph_relative = _relative(settings, settings.graph_file)
        journal_relative = _relative(settings, settings.journal_file)
        if not any(entry.path == journal_relative for entry in listing):
            journal_relative = None
        others = other_journals(listing, journal_relative)
        doing = "checking the destination"
        _destination(settings, destination)
        doing = "counting the free space at the destination"
        _space(destination, listing, _every_journal(journal_relative, others))
        destination = destination.resolve()
        partial = destination.with_name(destination.name + PARTIAL_SUFFIX)
        doing = "making the partial directory"
        try:
            partial.mkdir(mode=0o700)
        except OSError as failure:
            reason = failure.strerror or "a reason the system did not name"
            raise BackupError(
                DESTINATION,
                f"The partial directory {partial.name} could not be made: {reason}",
                "Make the destination's parent writable, or choose another destination",
            ) from None
        begun = True
        doing = "copying the files"
        digests = _copy_pass(partial, settings, listing)
        doing = "checking that the sources stayed the same"
        _stability(settings, listing, digests)
        doing = "counting the episodes of the graph copy"
        episodes = engine_pass(partial, listing, graph_relative)
        doing = "checking the journal copy"
        journal_pass(partial, listing, journal_relative)
        for other in others:
            journal_pass(
                partial,
                listing,
                other,
                message=_journal_message(other),
            )
        doing = "reading the copy back"
        _read_back(partial, listing, digests)
        doing = "writing the manifest"
        report = write_manifest(
            partial,
            destination,
            listing,
            digests,
            episodes,
            graph_relative,
            journal_relative,
            others,
        )
    except BaseException as failure:  # noqa: BLE001
        if begun:
            _remove_partial(partial)
        raise refusal_of(
            failure,
            began=begun,
            source=settings.data_dir,
            partial=partial,
            doing=doing,
            code=IO,
            command="backup",
        ) from None
    _warn_modes(destination)
    return report


def _relative(settings: IngestSettings, file: Path) -> str:
    """A source file's path relative to the data directory, which the checks have already proven."""
    return file.resolve().relative_to(settings.data_dir.resolve()).as_posix()


def other_journals(
    listing: list[SourceFile], journal_relative: str | None
) -> list[str]:
    """The journals of the listing other than the configured one: files at the top of the data directory named `ingest-<source id>.db`, sorted."""
    return sorted(
        entry.path
        for entry in listing
        if "/" not in entry.path
        and entry.path.startswith(JOURNAL_PREFIX)
        and entry.path.endswith(JOURNAL_SUFFIX)
        and entry.path != journal_relative
    )


def _every_journal(journal_relative: str | None, others: list[str]) -> list[str]:
    """The configured journal first, then the others, for the space count."""
    return ([journal_relative] if journal_relative is not None else []) + others


def _journal_message(journal_relative: str) -> str:
    """What a failing copy of another journal says: today's sentence with its file named."""
    return f"The journal copy {journal_relative} does not pass SQLite's integrity check"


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


def _space(
    destination: Path, listing: list[SourceFile], journal_relative: str | None
) -> None:
    """The listing's total, the journal's second copy and the margin must fit at the destination's parent."""
    required = (
        sum(entry.bytes for entry in listing)
        + second_copy_bytes(listing, journal_relative)
        + SPACE_MARGIN_BYTES
    )
    free = shutil.disk_usage(destination.parent).free
    if free < required:
        raise BackupError(
            NO_SPACE,
            f"The destination needs {required} bytes free, and {free} are",
            "Free space at the destination, or choose another",
        )


def _copy_pass(
    partial: Path, settings: IngestSettings, listing: list[SourceFile]
) -> dict[str, str]:
    """Every file of the listing, read in chunks, written as they come, hashed as it goes.

    Every file in the partial directory is private, and every directory under
    it is private.
    """
    digests: dict[str, str] = {}
    for entry in listing:
        target = partial / entry.path
        _make_directories(partial, entry.path)
        digests[entry.path] = _copy_file(settings.data_dir / entry.path, target)
    return digests


def _make_directories(partial: Path, relative: str) -> None:
    """The directories the file's relative path names, each private."""
    current = partial
    for part in relative.split("/")[:-1]:
        current = current / part
        current.mkdir(exist_ok=True, mode=0o700)


def _copy_file(source: Path, target: Path) -> str:
    """One file: each chunk fed to the SHA-256 as it is read, the file synced when it is complete."""
    digest = hashlib.sha256()
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as writing:
        with source.open("rb") as reading:
            while chunk := reading.read(CHUNK_BYTES):
                digest.update(chunk)
                writing.write(chunk)
        writing.flush()
        os.fsync(writing.fileno())
    return digest.hexdigest()


def _stability(
    settings: IngestSettings, listing: list[SourceFile], digests: dict[str, str]
) -> None:
    """The listing again, and every source again in full: a difference refuses the copy."""
    if list_sources(settings) != listing:
        raise BackupError(
            CHANGED,
            "The data directory changed while it was copied: the listing differs",
            STABILITY_HINT,
        )
    for entry in listing:
        if _digest_of(settings.data_dir / entry.path) != digests[entry.path]:
            raise BackupError(
                CHANGED, f"{entry.path} changed while it was copied", STABILITY_HINT
            )


def _digest_of(path: Path) -> str:
    """A file's SHA-256, read in chunks like the copy reads it."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def _read_back(
    partial: Path, listing: list[SourceFile], digests: dict[str, str]
) -> None:
    """Every copied file, read back from disk with `hashlib.file_digest`: what differs refuses."""
    for entry in listing:
        with (partial / entry.path).open("rb") as handle:
            if hashlib.file_digest(handle, "sha256").hexdigest() != digests[entry.path]:
                raise BackupError(
                    VERIFY_FAILED,
                    "A copied file no longer holds the bytes that were copied",
                    "Run the backup again",
                )


def _remove_partial(partial: Path) -> None:
    """The only removal a run makes: what this run itself made, and nothing else. A partial directory that is not there, because its name could not be taken off again, has nothing to remove."""
    if not os.path.lexists(partial):
        return
    try:
        shutil.rmtree(partial)
    except OSError:
        raise BackupError(
            IO,
            f"The partial directory {partial} could not be removed",
            "Remove it by hand, then run the backup again",
            began=True,
        ) from None


def _warn_modes(destination: Path) -> None:
    """One warning when the filesystem did not keep what was made private."""
    if destination.stat().st_mode & 0o077:
        print(
            escaped(
                f"Warning: the filesystem does not keep the private modes at {destination}, and the backup holds the whole graph"
            ),
            file=sys.stderr,
        )
