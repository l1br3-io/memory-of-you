"""The engine and the journal verify the copy: the store is opened read-only and counted, the journal answers `ok` to SQLite's own check, both on copies alone. A backup and a restore run the same passes and name their refusals with their own codes."""

import shutil
import sqlite3
import tempfile
from pathlib import Path

import relate

from memory_of_you.backup.manifest import (
    CHECK_PREFIX,
    VERIFY_FAILED,
    BackupError,
    SourceFile,
    writing,
)

COUNT_QUERY = "MATCH (n:Episodic) RETURN count(n) AS episodes"


def engine_pass(
    partial: Path,
    listing: list[SourceFile],
    graph_relative: str,
    code: str = VERIFY_FAILED,
) -> int:
    """The engine opens the graph copy read-only in the default namespace, counts the episodes, and the copy is left as it was found.

    The count is asked for by a name the query chooses, `episodes`, and read
    by it. An error of the engine at the open, the count or the close refuses
    the copy, and only the error's class name is said. A file that vanished
    from the copy refuses it; a file the engine added during this pass is
    removed, since it is bookkeeping the engine made from the copy.
    """
    try:
        connection = relate.connect(str(partial / graph_relative), read_only=True)
        try:
            counted = list(connection.execute(COUNT_QUERY))
        finally:
            connection.close()
    except Exception as error:  # noqa: BLE001
        raise BackupError(
            code,
            f"The graph copy could not be opened, counted or closed ({type(error).__name__})",
            "Run the command again",
        ) from None
    if len(counted) != 1:
        raise BackupError(
            code,
            "The graph copy answered more than one count",
            "Run the command again",
        )
    if "episodes" not in counted[0]:
        raise BackupError(
            code,
            "The graph copy answered without the count the query asked for",
            "Run the command again",
        )
    for entry in listing:
        if not (partial / entry.path).is_file():
            raise BackupError(
                code,
                f"{entry.path} is gone from the copy",
                "Run the command again",
            )
    for path in sorted(partial.rglob("*")):
        relative = path.relative_to(partial).as_posix()
        if path.is_file() and relative not in {entry.path for entry in listing}:
            path.unlink()
    return counted[0]["episodes"]


def _second_copy_names(journal_relative: str) -> tuple[str, str, str]:
    """The journal, and the siblings that travel with it when they are in the listing."""
    return (journal_relative, f"{journal_relative}-wal", f"{journal_relative}-shm")


def second_copy_bytes(listing: list, journals: list[str]) -> int:
    """The bytes the journal pass copies a second time for each journal, so that the space count asks for them too."""
    names: set[str] = set()
    for journal_relative in journals:
        names.update(_second_copy_names(journal_relative))
    return sum(entry.bytes for entry in listing if entry.path in names)


def journal_pass(
    partial: Path,
    listing: list[SourceFile],
    journal_relative: str | None,
    code: str = VERIFY_FAILED,
    message: str = "The journal copy does not pass SQLite's integrity check",
) -> None:
    """A copy of the journal copy, beside its `-wal` and `-shm` siblings when they travelled, answers exactly one row holding `ok`.

    The check runs in a directory whose name is drawn under the prefix the
    Contract names, inside the partial directory, and that directory is
    removed after; the command's own copies are never opened by SQLite. A
    copy that fails is named after its file of the listing, not after the
    check. `message` is what a failing copy says: today's sentence for the
    configured journal, and the same sentence with its file named for any
    other.
    """
    if journal_relative is None:
        return
    check = Path(tempfile.mkdtemp(prefix=CHECK_PREFIX, dir=partial))
    try:
        for name in _second_copy_names(journal_relative):
            if not any(entry.path == name for entry in listing):
                continue
            target = check / name
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with writing(partial / name):
                shutil.copyfile(partial / name, target)
        try:
            connection = sqlite3.connect(check / journal_relative)
            try:
                rows = list(connection.execute("PRAGMA integrity_check"))
            finally:
                connection.close()
        except sqlite3.Error:
            raise BackupError(code, message, "Run the command again") from None
    finally:
        shutil.rmtree(check, ignore_errors=True)
    if rows != [("ok",)]:
        raise BackupError(code, message, "Run the command again")
