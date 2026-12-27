"""The restore of a backup: the manifest is checked as data before anything is written, what is written is verified like a backup, and the directory is renamed only when everything holds."""

import hashlib
import os
import shutil
import sys
from importlib.metadata import version as package_version
from pathlib import Path

from memory_of_you.backup.manifest import (
    CHUNK_BYTES,
    PARTIAL_SUFFIX,
    RESTORE_DESTINATION,
    RESTORE_IO,
    RESTORE_NO_SPACE,
    RESTORE_VERIFY_FAILED,
    SPACE_MARGIN_BYTES,
    BackupError,
    RestoreReport,
    SourceFile,
    checked_files,
    read_manifest,
)
from memory_of_you.backup.verify import engine_pass, journal_pass
from memory_of_you.ingest import IngestSettings


def restore_backup(
    settings: IngestSettings, backup_dir: Path, into: Path | None
) -> RestoreReport:
    """The manifest is read as data and never as an instruction: the shape, then every path, then every file, then the destination.

    Nothing is written before the whole backup has been checked. The written
    files are verified by the same passes as a backup, all or nothing, and the
    manifest is not restored: the data directory holds the graph and the
    journal, and a manifest left in it would be copied by the next backup and
    would describe an older state.
    """
    manifest = read_manifest(backup_dir)
    files = checked_files(backup_dir, manifest)
    into = into if into is not None else settings.data_dir
    _destination(settings, into)
    _space(into, manifest)
    _versions_line(manifest)
    into = into.resolve()
    partial = into.with_name(into.name + PARTIAL_SUFFIX)
    try:
        written = _write_pass(partial, backup_dir, files, manifest)
        episodes = engine_pass(
            partial, written, manifest["graph"], code=RESTORE_VERIFY_FAILED
        )
        journal_pass(partial, written, manifest["journal"], code=RESTORE_VERIFY_FAILED)
        if episodes != manifest["episodes"]:
            raise BackupError(
                RESTORE_VERIFY_FAILED,
                f"The restored graph holds {episodes} episodes, and the manifest says {manifest['episodes']}",
                "Run the restore again",
            )
        _read_back(partial, files, manifest)
        os.rename(partial, into)
    except (BackupError, OSError) as failure:
        _remove_partial(partial)
        if isinstance(failure, OSError):
            failure = BackupError(
                RESTORE_IO, "A file could not be restored", "Run the restore again"
            )
        raise BackupError(
            failure.code, failure.message, failure.hint, began=True
        ) from None
    return RestoreReport(len(files), manifest["episodes"], into)


def _destination(settings: IngestSettings, into: Path) -> None:
    """The destination must be absent, with an existing parent, and no leftover partial beside it."""
    if os.path.lexists(into):
        raise BackupError(
            RESTORE_DESTINATION,
            f"The destination {into} exists already",
            "Choose a directory that does not exist; nothing is merged into one that does",
        )
    resolved = into.resolve()
    if not resolved.parent.is_dir():
        raise BackupError(
            RESTORE_DESTINATION,
            f"The destination's parent {resolved.parent} does not exist",
            "Make the parent directory, or choose a destination whose parent exists",
        )
    partial = into.with_name(into.name + PARTIAL_SUFFIX)
    if os.path.lexists(partial):
        raise BackupError(
            RESTORE_DESTINATION,
            f"A leftover {partial.name} from an earlier run is beside the destination",
            "Remove it or choose another destination; this run did not touch it",
        )
    if resolved == settings.data_dir.resolve():
        for name, file in (
            ("the graph file", settings.graph_file),
            ("the journal file", settings.journal_file),
        ):
            if not file.resolve().is_relative_to(resolved):
                raise BackupError(
                    RESTORE_DESTINATION,
                    f"{name} is configured outside the data directory",
                    "Point MOY_GRAPH_PATH and MOY_JOURNAL_PATH inside the data directory, or restore into another directory",
                )


def _space(into: Path, manifest: dict) -> None:
    """The manifest's total plus the margin must fit at the destination's parent."""
    required = sum(entry["bytes"] for entry in manifest["files"]) + SPACE_MARGIN_BYTES
    free = shutil.disk_usage(into.parent).free
    if free < required:
        raise BackupError(
            RESTORE_NO_SPACE,
            f"The destination needs {required} bytes free, and {free} are",
            "Free space at the destination, or choose another",
        )


def _versions_line(manifest: dict) -> None:
    """One line before anything is written, when the engine of the backup is not the engine installed."""
    recorded = manifest["versions"]["relate-db"]
    installed = package_version("relate-db")
    if recorded == installed:
        return
    print(
        f"Note: the backup was made by relate-db {recorded}, and {installed} is installed; the next `just serve` will be the first to open the restored graph with the installed engine, so keep the backup",
        file=sys.stderr,
    )


def _write_pass(
    partial: Path, backup_dir: Path, files: list, manifest: dict
) -> list[SourceFile]:
    """The manifest's files, written private into the partial directory, read from the backup and hashed as they go.

    The partial directory is private, every file in it is private, and every
    directory under it is private.
    """
    partial.mkdir(mode=0o700)
    digests = {entry["path"]: entry["sha256"] for entry in manifest["files"]}
    written: list[SourceFile] = []
    for row in files:
        target = partial / row.path
        current = partial
        for part in row.path.split("/")[:-1]:
            current = current / part
            current.mkdir(exist_ok=True, mode=0o700)
        digest = hashlib.sha256()
        descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as writing:
            with (backup_dir / row.path).open("rb") as reading:
                while chunk := reading.read(CHUNK_BYTES):
                    digest.update(chunk)
                    writing.write(chunk)
            writing.flush()
            os.fsync(writing.fileno())
        if digest.hexdigest() != digests[row.path]:
            raise BackupError(
                RESTORE_VERIFY_FAILED,
                f"{row.path} was not written with the bytes the manifest records",
                "Run the restore again",
            )
        written.append(SourceFile(row.path, row.bytes))
    return written


def _read_back(partial: Path, files: list, manifest: dict) -> None:
    """Every written file, read back from disk with `hashlib.file_digest` and compared with the manifest's digest."""
    digests = {entry["path"]: entry["sha256"] for entry in manifest["files"]}
    for row in files:
        with (partial / row.path).open("rb") as handle:
            if hashlib.file_digest(handle, "sha256").hexdigest() != digests[row.path]:
                raise BackupError(
                    RESTORE_VERIFY_FAILED,
                    "A restored file no longer holds the bytes that were written",
                    "Run the restore again",
                )


def _remove_partial(partial: Path) -> None:
    """The only removal a restore makes: what this run itself made, and nothing else."""
    try:
        shutil.rmtree(partial)
    except OSError:
        raise BackupError(
            RESTORE_IO,
            f"The partial directory {partial} could not be removed",
            "Remove it by hand, then run the restore again",
        ) from None
