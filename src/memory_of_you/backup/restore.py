"""The restore of a backup: the manifest is checked as data before anything is written, and what is written is verified before it is named."""

import os
import shutil
from pathlib import Path

from memory_of_you.backup.manifest import (
    PARTIAL_SUFFIX,
    RESTORE_DESTINATION,
    RESTORE_NO_SPACE,
    SPACE_MARGIN_BYTES,
    BackupError,
    RestoreReport,
    checked_files,
    read_manifest,
)
from memory_of_you.ingest import IngestSettings


def restore_backup(
    settings: IngestSettings, backup_dir: Path, into: Path | None
) -> RestoreReport:
    """The manifest is read as data and never as an instruction: the shape, then every path, then every file, then the destination.

    Nothing is written before the whole backup has been checked; the writing,
    the verification and the rename are the next task.
    """
    manifest = read_manifest(backup_dir)
    checked_files(backup_dir, manifest)
    into = into if into is not None else settings.data_dir
    _destination(settings, into)
    _space(into, manifest)
    raise NotImplementedError("the writing passes are the next task")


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
