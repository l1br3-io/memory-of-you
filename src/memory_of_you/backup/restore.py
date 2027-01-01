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
    RESTORE_FILE,
    RESTORE_IO,
    RESTORE_NO_SPACE,
    RESTORE_VERIFY_FAILED,
    SPACE_MARGIN_BYTES,
    BackupError,
    RestoreReport,
    SourceFile,
    checked_files,
    escaped,
    io_hint,
    io_message,
    name_in_place,
    read_manifest,
    refusal_of,
    writing,
)
from memory_of_you.backup.verify import (
    engine_pass,
    journal_pass,
    second_copy_bytes,
)
from memory_of_you.ingest import IngestSettings


def restore_backup(
    settings: IngestSettings, backup_dir: Path, into: Path | None
) -> RestoreReport:
    """The manifest is read as data and never as an instruction: the shape, then every path, then every file, then the destination.

    Nothing is written before the whole backup has been checked. The written
    files are verified by the same passes as a backup, all or nothing, and the
    manifest is not restored: the data directory holds the graph and the
    journal, and a manifest left in it would be copied by the next backup and
    would describe an older state. Whatever is raised inside the run, an
    interrupt included, the partial directory is removed first and the run
    refuses in the envelope.
    """
    partial = None
    begun = False
    doing = "reading the manifest"
    try:
        manifest = read_manifest(backup_dir)
        doing = "checking the files of the backup"
        try:
            files = checked_files(backup_dir, manifest)
        except OSError as failure:
            raise BackupError(
                RESTORE_FILE,
                io_message(
                    failure,
                    source=backup_dir,
                    partial=None,
                    doing=doing,
                    what="The restore",
                ),
                io_hint(failure, "restore"),
            ) from None
        into = into if into is not None else settings.data_dir
        doing = "checking the destination"
        _destination(settings, backup_dir, into)
        doing = "counting the free space at the destination"
        _space(into, manifest, files)
        _versions_line(manifest)
        into = into.resolve()
        partial = into.with_name(into.name + PARTIAL_SUFFIX)
        doing = "making the partial directory"
        try:
            partial.mkdir(mode=0o700)
        except OSError as failure:
            reason = failure.strerror or "a reason the system did not name"
            raise BackupError(
                RESTORE_DESTINATION,
                f"The partial directory {partial.name} could not be made: {reason}",
                "Make the destination's parent writable, or choose another destination",
            ) from None
        begun = True
        doing = "writing the files"
        written = _write_pass(partial, backup_dir, files, manifest)
        doing = "counting the episodes of the restored graph"
        episodes = engine_pass(
            partial, written, manifest["graph"], code=RESTORE_VERIFY_FAILED
        )
        doing = "checking the journal copy"
        journal_pass(partial, written, manifest["journal"], code=RESTORE_VERIFY_FAILED)
        for other in manifest["journals"]:
            journal_pass(
                partial,
                written,
                other,
                code=RESTORE_VERIFY_FAILED,
                message=_journal_message(other),
            )
        if episodes != manifest["episodes"]:
            raise BackupError(
                RESTORE_VERIFY_FAILED,
                f"The restored graph holds {episodes} episodes, and the manifest says {manifest['episodes']}",
                "Run the restore again",
            )
        doing = "reading the written files back"
        _read_back(partial, files, manifest)
        doing = "renaming the partial directory into place"
        name_in_place(partial, into, code=RESTORE_IO, command="restore")
    except BaseException as failure:  # noqa: BLE001
        if begun:
            _remove_partial(partial)
        raise refusal_of(
            failure,
            began=begun,
            source=backup_dir,
            partial=partial,
            doing=doing,
            code=RESTORE_IO,
            command="restore",
        ) from None
    return RestoreReport(len(files), manifest["episodes"], into)


def _every_journal(manifest: dict) -> list[str]:
    """The configured journal first, then the others the manifest lists, for the space count."""
    first = manifest["journal"]
    return ([first] if first is not None else []) + list(manifest["journals"])


def _journal_message(journal_relative: str) -> str:
    """What a failing copy of another journal says: today's sentence with its file named."""
    return f"The journal copy {journal_relative} does not pass SQLite's integrity check"


def _destination(settings: IngestSettings, backup_dir: Path, into: Path) -> None:
    """The destination must be absent, with an existing parent and no leftover partial beside it, and neither under a `.git` entry nor inside the backup directory; the data directory is the one exception to the rule of `.git`."""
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
    data = settings.data_dir.resolve()
    if resolved.is_relative_to(backup_dir.resolve()):
        raise BackupError(
            RESTORE_DESTINATION,
            f"The destination {into} lies inside the backup directory",
            "Restore into a directory outside the backup, which a restore reads and must not change",
        )
    # The data directory usually sits inside the checkout, under the
    # repository's `.git`, which the repository's `.gitignore` ignores.
    if resolved != data:
        for ancestor in (resolved.parent, *resolved.parent.parents):
            if os.path.lexists(ancestor / ".git"):
                raise BackupError(
                    RESTORE_DESTINATION,
                    f"A .git entry sits at or above the destination's parent ({ancestor})",
                    "A restore holds the whole graph, and a repository is one `git add` from taking it; choose a destination outside any repository",
                )
    if resolved == data:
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
    partial = into.with_name(into.name + PARTIAL_SUFFIX)
    if os.path.lexists(partial):
        raise BackupError(
            RESTORE_DESTINATION,
            f"A leftover {partial.name} from an earlier run is beside the destination",
            "Remove it or choose another destination; this run did not touch it",
        )


def _space(into: Path, manifest: dict, files: list) -> None:
    """The manifest's total, every journal's second copy and the margin must fit at the destination's parent."""
    required = (
        sum(entry["bytes"] for entry in manifest["files"])
        + second_copy_bytes(files, _every_journal(manifest))
        + SPACE_MARGIN_BYTES
    )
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
        escaped(
            f"Note: the backup was made by relate-db {recorded}, and {installed} is installed; the next `just serve` will be the first to open the restored graph with the installed engine, so keep the backup"
        ),
        file=sys.stderr,
    )


def _write_pass(
    partial: Path, backup_dir: Path, files: list, manifest: dict
) -> list[SourceFile]:
    """The manifest's files, written private into the partial directory, read from the backup and hashed as they go.

    Every file in the partial directory is private, and every directory under
    it is private. A failure the system leaves unnamed is named after the
    file being written.
    """
    digests = {entry["path"]: entry["sha256"] for entry in manifest["files"]}
    written: list[SourceFile] = []
    for row in files:
        target = partial / row.path
        current = partial
        for part in row.path.split("/")[:-1]:
            current = current / part
            current.mkdir(exist_ok=True, mode=0o700)
        digest = hashlib.sha256()
        with writing(target):
            descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "wb") as handle:
                with (backup_dir / row.path).open("rb") as reading:
                    while chunk := reading.read(CHUNK_BYTES):
                        digest.update(chunk)
                        handle.write(chunk)
                handle.flush()
                os.fsync(handle.fileno())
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
    """The only removal a restore makes: what this run itself made, and nothing else. A partial directory that is not there, because its name could not be taken off again, has nothing to remove."""
    if not os.path.lexists(partial):
        return
    try:
        shutil.rmtree(partial)
    except OSError:
        raise BackupError(
            RESTORE_IO,
            f"The partial directory {partial} could not be removed",
            "Remove it by hand, then run the restore again",
            began=True,
        ) from None
