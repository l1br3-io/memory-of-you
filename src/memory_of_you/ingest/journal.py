"""The journal: one export's progress in SQLite, holding ids and hashes and nothing personal."""

import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Self

from memory_of_you.errors import MoyError
from memory_of_you.ingest.episodes import EpisodePlan
from memory_of_you.ingest.settings import IngestSettings
from memory_of_you.telegram_export.model import Chat, Export
from memory_of_you.telegram_export.parser import RESULT_FILE

SCHEMA_VERSION = "1"
# One run uses the journal at a time. A second one holding it is refused, not waited for.
LOCK_WAIT_SECONDS = 0.2
FINGERPRINT_KEY = "export_fingerprint"

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chats (
    chat_id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    parsed_messages INTEGER NOT NULL,
    episodes INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS episodes (
    uuid TEXT PRIMARY KEY,
    chat_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    start_ordinal INTEGER NOT NULL,
    first_id INTEGER NOT NULL,
    last_id INTEGER NOT NULL,
    message_count INTEGER NOT NULL,
    body_hash TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending', 'done', 'failed')),
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    updated_at TEXT NOT NULL
);
"""


class IngestError(MoyError):
    """An error of an ingest run: `EXPORT_CHANGED`, `PLAN_UNRECONCILED`, `JOURNAL_UNAVAILABLE`, `OLLAMA_UNREACHABLE` or `OLLAMA_MODEL_MISSING`."""


def export_fingerprint(export_dir: Path, export: Export) -> str:
    """What ties a journal to one export: the result file's size and modification time, then the chat and message counts."""
    stat = (export_dir / RESULT_FILE).stat()
    return f"{stat.st_size}:{stat.st_mtime_ns}:{len(export.chats)}:{export.message_count()}"


class Journal:
    """One export's progress: ids, hashes and states, never a text or a name. `close` releases it, and so does a `with` block."""

    def __init__(self, connection: sqlite3.Connection, path: Path) -> None:
        self._connection = connection
        self._path = path

    def record_chat(self, chat: Chat, parsed_messages: int, episodes: int) -> None:
        """A chat's kind and its two counts, brought up to date; its name is never written."""
        with self._writing():
            self._connection.execute(
                "INSERT INTO chats (chat_id, kind, parsed_messages, episodes)"
                " VALUES (?, ?, ?, ?) ON CONFLICT (chat_id) DO UPDATE SET"
                " kind = excluded.kind, parsed_messages = excluded.parsed_messages,"
                " episodes = excluded.episodes",
                (chat.id, chat.kind.value, parsed_messages, episodes),
            )

    def record_episodes(self, plans: Sequence[EpisodePlan]) -> None:
        """Every plan as pending, unless its uuid is already in the journal: that row is left exactly as it was."""
        now = _now()
        with self._writing():
            self._connection.executemany(
                "INSERT OR IGNORE INTO episodes (uuid, chat_id, name, start_ordinal,"
                " first_id, last_id, message_count, body_hash, status, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)",
                [
                    (
                        plan.uuid,
                        plan.chat_id,
                        plan.name,
                        plan.start_ordinal,
                        plan.first_id,
                        plan.last_id,
                        plan.message_count,
                        plan.body_hash,
                        now,
                    )
                    for plan in plans
                ],
            )

    def mark_done(self, uuid: str) -> None:
        """One episode marked done, whatever went wrong with it before: every message of it is in the graph."""
        with self._writing():
            self._connection.execute(
                "UPDATE episodes SET status = 'done', last_error = NULL, updated_at = ?"
                " WHERE uuid = ?",
                (_now(), uuid),
            )

    def mark_failed(self, uuid: str, error_code: str) -> None:
        """One episode marked failed: one attempt more, the error's code kept and nothing of its text."""
        with self._writing():
            self._connection.execute(
                "UPDATE episodes SET status = 'failed', attempts = attempts + 1,"
                " last_error = ?, updated_at = ? WHERE uuid = ?",
                (error_code, _now(), uuid),
            )

    def reset_failed(self) -> None:
        """Every failed episode pending again, its attempt count back to zero and its error forgotten."""
        with self._writing():
            self._connection.execute(
                "UPDATE episodes SET status = 'pending', attempts = 0, last_error = NULL,"
                " updated_at = ? WHERE status = 'failed'",
                (_now(),),
            )

    def done_messages(self) -> dict[int, int]:
        """For each chat, how many parsed messages sit in its done episodes, counted from `episodes` each time."""
        try:
            found = self._connection.execute(
                "SELECT chat_id, SUM(message_count) FROM episodes"
                " WHERE status = 'done' GROUP BY chat_id"
            ).fetchall()
        except sqlite3.Error as error:
            raise _unavailable(self._path) from error
        return dict(found)

    def states(self) -> dict[str, tuple[str, int]]:
        """The status and the attempt count of every episode, by uuid, read from `episodes` each time."""
        try:
            return {
                uuid: (status, attempts)
                for uuid, status, attempts in self._connection.execute(
                    "SELECT uuid, status, attempts FROM episodes"
                ).fetchall()
            }
        except sqlite3.Error as error:
            raise _unavailable(self._path) from error

    def counts(self, chat_id: int) -> tuple[int, int]:
        """How many of a chat's episodes are done, and how many failed, counted from `episodes` each time."""
        try:
            found = dict(
                self._connection.execute(
                    "SELECT status, COUNT(*) FROM episodes"
                    " WHERE chat_id = ? AND status IN ('done', 'failed') GROUP BY status",
                    (chat_id,),
                ).fetchall()
            )
        except sqlite3.Error as error:
            raise _unavailable(self._path) from error
        return found.get("done", 0), found.get("failed", 0)

    def close(self) -> None:
        """Releases the journal; the last connection to close folds the WAL file back into the database."""
        try:
            self._connection.close()
        except sqlite3.Error as error:
            raise _unavailable(self._path) from error

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    @contextmanager
    def _writing(self) -> Iterator[None]:
        """One write transaction: committed on success, and rolled back and reported when the journal cannot be written."""
        try:
            with self._connection:
                yield
        except sqlite3.Error as error:
            raise _unavailable(self._path) from error


def open_journal(settings: IngestSettings, fingerprint: str) -> Journal:
    """The journal for one export at `settings.journal_file`, made on first use: another export's raises `EXPORT_CHANGED`, and one that cannot be opened or written `JOURNAL_UNAVAILABLE`."""
    path = settings.journal_file
    connection: sqlite3.Connection | None = None
    stored = None
    failure = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(path, timeout=LOCK_WAIT_SECONDS)
        connection.execute("PRAGMA journal_mode = WAL")
        connection.executescript(SCHEMA)
        with connection:
            connection.executemany(
                "INSERT OR IGNORE INTO meta (key, value) VALUES (?, ?)",
                [(FINGERPRINT_KEY, fingerprint), ("schema_version", SCHEMA_VERSION)],
            )
        stored = _stored_fingerprint(connection)
    except (OSError, sqlite3.Error):
        failure = _unavailable(path)
    if failure is None and stored != fingerprint:
        failure = _changed(settings)
    if failure is not None:
        if connection is not None:
            connection.close()
        raise failure
    return Journal(connection, path)


def _stored_fingerprint(connection: sqlite3.Connection) -> str:
    row = connection.execute(
        "SELECT value FROM meta WHERE key = ?", (FINGERPRINT_KEY,)
    ).fetchone()
    return str(row[0])


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _unavailable(path: Path) -> IngestError:
    return IngestError(
        "JOURNAL_UNAVAILABLE",
        "The ingest journal cannot be used",
        f"Check that {path} and its folder can be written, and that no other ingest run is open",
    )


def _changed(settings: IngestSettings) -> IngestError:
    return IngestError(
        "EXPORT_CHANGED",
        "The journal belongs to another export",
        f"Remove {settings.journal_file} and {settings.graph_file} to start over",
    )
