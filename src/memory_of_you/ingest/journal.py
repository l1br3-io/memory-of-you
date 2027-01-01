"""The journal: one export's progress in SQLite, holding ids and hashes and nothing personal."""

import json
import sqlite3
from collections import Counter
from collections.abc import Collection, Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Self

from memory_of_you.errors import MoyError
from memory_of_you.ingest.episodes import TELEGRAM_ID, EpisodePlan
from memory_of_you.ingest.settings import IngestSettings
from memory_of_you.ingest.source import journal_file_for
from memory_of_you.telegram_export.model import Conversation, Export
from memory_of_you.telegram_export.parser import RESULT_FILE

SCHEMA_VERSION = "2"
# One run uses the journal at a time. A second one holding it is refused, not waited for.
LOCK_WAIT_SECONDS = 0.2
FINGERPRINT_KEY = "export_fingerprint"
# The episode limits of the run that made the journal, "<messages>:<characters>:<hours>".
# A journal written under other limits holds another plan, so such a run is refused.
LIMITS_KEY = "episode_limits"
# The source whose episodes the journal holds. One graph holds every source, so the
# journal alone keeps them apart.
SOURCE_KEY = "source"
# The account that made the export the journal belongs to, written once by a run
# of a source that says it. A catch-up compares it; a plain run never does.
INSTANCE_KEY = "source_instance"

# Marks a uuid `record_episodes` was asked about that no row holds, beside the
# `None` a migrated row holds when it has no ids yet.
_ABSENT = object()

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
    updated_at TEXT NOT NULL,
    message_ids TEXT
);
"""


class IngestError(MoyError):
    """An error of an ingest run: `EXPORT_CHANGED`, `SOURCE_CHANGED`, `LIMITS_CHANGED`, `PLAN_UNRECONCILED`, `JOURNAL_UNAVAILABLE`, `OLLAMA_UNREACHABLE`, `OLLAMA_MODEL_MISSING`, `CATCH_UP_UNSUPPORTED`, `INSTANCE_CHANGED` or `EPISODE_COLLISION`."""


def export_fingerprint(export_dir: Path, export: Export) -> str:
    """What ties a journal to one export: the result file's size and modification time, then the chat and message counts."""
    stat = (export_dir / RESULT_FILE).stat()
    return f"{stat.st_size}:{stat.st_mtime_ns}:{len(export.chats)}:{export.message_count()}"


class Journal:
    """One export's progress: ids, hashes and states, never a text or a name. `close` releases it, and so does a `with` block."""

    def __init__(
        self, connection: sqlite3.Connection, path: Path, settings: IngestSettings
    ) -> None:
        self._connection = connection
        self._path = path
        self._settings = settings

    def record_chat(
        self, chat: "Conversation", parsed_messages: int, episodes: int
    ) -> None:
        """A conversation's kind and its two counts, brought up to date; its name is never written."""
        with self._writing():
            self._connection.execute(
                "INSERT INTO chats (chat_id, kind, parsed_messages, episodes)"
                " VALUES (?, ?, ?, ?) ON CONFLICT (chat_id) DO UPDATE SET"
                " kind = excluded.kind, parsed_messages = excluded.parsed_messages,"
                " episodes = excluded.episodes",
                (chat.id, str(chat.kind), parsed_messages, episodes),
            )

    def record_episodes(self, plans: Sequence[EpisodePlan]) -> None:
        """Every plan as pending with its ids as JSON text, unless its uuid is already in the journal: that row is left exactly as it was, takes the plan's ids when it holds none, and stops the run `EPISODE_COLLISION` when it holds others. The check sits inside the insert's transaction, so a collision leaves nothing of the call recorded."""
        now = _now()
        with self._writing():
            held = {
                uuid: None if ids is None else json.loads(ids)
                for uuid, ids in self._connection.execute(
                    "SELECT uuid, message_ids FROM episodes"
                    f" WHERE uuid IN ({', '.join('?' * len(plans))})",
                    [plan.uuid for plan in plans],
                ).fetchall()
            }
            for plan in plans:
                ids = list(plan.message_ids)
                known = held.get(plan.uuid, _ABSENT)
                if known is _ABSENT:
                    self._connection.execute(
                        "INSERT INTO episodes (uuid, chat_id, name, start_ordinal,"
                        " first_id, last_id, message_count, body_hash, status,"
                        " updated_at, message_ids)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)",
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
                            json.dumps(ids),
                        ),
                    )
                elif known is None:
                    self._connection.execute(
                        "UPDATE episodes SET message_ids = ? WHERE uuid = ?",
                        (json.dumps(ids), plan.uuid),
                    )
                elif known != ids:
                    raise IngestError(
                        "EPISODE_COLLISION",
                        "An episode this export would add has the name of one already"
                        " in the graph",
                        f"Remove {self._settings.journal_file}"
                        f" and {self._settings.graph_file} to start over",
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

    def covered_ids(self) -> dict[int, Counter[int]]:
        """Per chat, how many of each message id its done episodes hold; a journal that was never migrated holds none."""
        if not self._holds_ids():
            return {}
        try:
            rows = self._connection.execute(
                "SELECT chat_id, message_ids FROM episodes WHERE status = 'done'"
            ).fetchall()
        except sqlite3.Error as error:
            raise _unavailable(self._path) from error
        coverage: dict[int, Counter[int]] = {}
        for chat_id, ids in rows:
            if ids is None:
                continue
            coverage.setdefault(int(chat_id), Counter()).update(json.loads(ids))
        return coverage

    def done_without_ids(self) -> int:
        """How many done episodes hold no ids: every done row on a journal that was never migrated, else the rows whose `message_ids` is NULL."""
        try:
            found = self._connection.execute(
                "SELECT COUNT(*) FROM episodes WHERE status = 'done'"
                + (" AND message_ids IS NULL" if self._holds_ids() else "")
            ).fetchone()
        except sqlite3.Error as error:
            raise _unavailable(self._path) from error
        return int(found[0])

    def forget_undone(self) -> None:
        """Every episode row that is not done is removed; the done rows keep their status and their attempts."""
        with self._writing():
            self._connection.execute("DELETE FROM episodes WHERE status != 'done'")

    def episodes_of(self, chat_id: int) -> int:
        """How many rows the conversation holds in the journal, every status among them, counted from `episodes` each time. The reader a resumed run's table takes its episodes column from (carried 2027-01-01 from telegram-media, its Task 12)."""
        try:
            found = self._connection.execute(
                "SELECT COUNT(*) FROM episodes WHERE chat_id = ?", (chat_id,)
            ).fetchone()
        except sqlite3.Error as error:
            raise _unavailable(self._path) from error
        return int(found[0])

    def done_episodes(self, chat_ids: Collection[int]) -> int:
        """How many done episodes belong to the chats named, counted from `episodes` each time."""
        named = list(chat_ids)
        try:
            found = self._connection.execute(
                "SELECT COUNT(*) FROM episodes WHERE status = 'done'"
                f" AND chat_id IN ({', '.join(['?'] * len(named))})",
                named,
            ).fetchone()
        except sqlite3.Error as error:
            raise _unavailable(self._path) from error
        return int(found[0])

    def _holds_ids(self) -> bool:
        """Whether the episodes table has the `message_ids` column: a journal that was never migrated has none."""
        found = self._connection.execute(
            "SELECT EXISTS (SELECT 1 FROM pragma_table_info('episodes')"
            " WHERE name = 'message_ids')"
        ).fetchone()
        return bool(found[0])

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


def open_journal(
    settings: IngestSettings,
    fingerprint: str,
    source: str = TELEGRAM_ID,
    *,
    instance: str | None = None,
    catch_up: bool = False,
) -> Journal:
    """The journal of `source` for one export, at the file `journal_file_for` names: made on first use under the episode limits of that run. Another source's raises `SOURCE_CHANGED`, another export's `EXPORT_CHANGED`, one written under other limits `LIMITS_CHANGED`, and one that cannot be opened or written `JOURNAL_UNAVAILABLE`. A journal older than the source row is adopted: with no episode it takes this run's source, with one it is Telegram's. The account `instance` names is written once and never compared by a plain run. A catch-up, asked with `catch_up=True`, refuses an export that says no account before anything is opened, and after the source and limits checks refuses a journal of another account `INSTANCE_CHANGED` and one whose done rows hold no ids `CATCH_UP_UNSUPPORTED`; it takes this run's fingerprint, and a fingerprint that moved leaves every row that is not done out first."""
    if catch_up and instance is None:
        # Before anything is opened: the export does not say which account made it.
        raise IngestError(
            "INSTANCE_CHANGED",
            "This export does not say which account made it",
            "Export again with personal information selected",
        )

    path = journal_file_for(settings, source)
    limits = _limits(settings)
    connection: sqlite3.Connection | None = None
    stored = None
    stored_limits = None
    failure = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(path, timeout=LOCK_WAIT_SECONDS)
        connection.execute("PRAGMA journal_mode = WAL")
        connection.executescript(SCHEMA)
        _migrate(connection)
        stored_source = _stored(connection, SOURCE_KEY)
        if stored_source is None and _holds_episodes(connection):
            # Older than the source row: only Telegram could have written it.
            stored_source = TELEGRAM_ID
        if stored_source is not None and stored_source != source:
            failure = _other_source(source)
        elif _stored(connection, LIMITS_KEY) is None and _holds_episodes(connection):
            # Made before the limits were pinned, so it cannot say which it was written under.
            failure = _other_limits(path, settings, source, None, limits)
        else:
            rows = [
                (SOURCE_KEY, source),
                (FINGERPRINT_KEY, fingerprint),
                ("schema_version", SCHEMA_VERSION),
                (LIMITS_KEY, limits),
            ]
            if instance is not None and not catch_up:
                # A plain run writes the account once; a catch-up compares the
                # row and takes this run's fingerprint instead.
                rows.append((INSTANCE_KEY, instance))
            with connection:
                connection.executemany(
                    "INSERT OR IGNORE INTO meta (key, value) VALUES (?, ?)", rows
                )
            stored = _stored(connection, FINGERPRINT_KEY)
            stored_limits = _stored(connection, LIMITS_KEY)
    except (OSError, sqlite3.Error):
        failure = _unavailable(path)
    if failure is None and stored_limits != limits:
        failure = _other_limits(path, settings, source, stored_limits, limits)
    if failure is None and catch_up:
        stored_instance = (
            None if connection is None else _stored(connection, INSTANCE_KEY)
        )
        if stored_instance is None:
            failure = _without_instance(settings)
        elif stored_instance != instance:
            failure = _other_instance(settings)
    if failure is None and catch_up:
        failure = _before_catch_up(connection, settings)
    if failure is None and not catch_up and stored != fingerprint:
        failure = _changed(path, settings, source)
    if failure is not None:
        if connection is not None:
            connection.close()
        raise failure
    if catch_up and stored != fingerprint:
        # The journal moves to this export; the rows that are not done go first,
        # in the same transaction as the fingerprint.
        with connection:
            connection.execute("DELETE FROM episodes WHERE status != 'done'")
            connection.execute(
                "UPDATE meta SET value = ? WHERE key = 'export_fingerprint'",
                (fingerprint,),
            )
    return Journal(connection, path, settings)


def _migrate(connection: sqlite3.Connection) -> None:
    """A journal of the first schema gains `message_ids` and reads `schema_version` `"2"` after: one `ALTER TABLE` and one `UPDATE`, in one transaction, its rows untouched. The column is always appended last, so a journal made new and a migrated one list their columns in the same order."""
    found = connection.execute(
        "SELECT EXISTS (SELECT 1 FROM pragma_table_info('episodes')"
        " WHERE name = 'message_ids')"
    ).fetchone()
    if found[0]:
        return
    with connection:
        connection.execute("ALTER TABLE episodes ADD COLUMN message_ids TEXT")
        connection.execute(
            "UPDATE meta SET value = ? WHERE key = 'schema_version'",
            (SCHEMA_VERSION,),
        )


def read_journal(
    settings: IngestSettings, source: str = TELEGRAM_ID, *, instance: str | None = None
) -> Journal | None:
    """The journal of `source`, opened only to read: `None` when no journal file is there, else a `Journal` on a connection opened `mode=ro`. It makes the checks a catch-up's dry run makes — another source's raises `SOURCE_CHANGED`, one written under other limits `LIMITS_CHANGED`, one of another account or of no account `INSTANCE_CHANGED`, and one whose done rows hold no ids `CATCH_UP_UNSUPPORTED` — and one that cannot be opened `JOURNAL_UNAVAILABLE`. A method that writes raises `JOURNAL_UNAVAILABLE` on it, since SQLite refuses the write."""

    path = journal_file_for(settings, source)
    if not path.is_file():
        return None
    limits = _limits(settings)
    failure = None
    try:
        connection = sqlite3.connect(
            path.as_uri() + "?mode=ro", uri=True, timeout=LOCK_WAIT_SECONDS
        )
    except sqlite3.Error:
        raise _unavailable(path) from None
    try:
        stored_source = _stored(connection, SOURCE_KEY)
        if stored_source is None and _holds_episodes(connection):
            # Older than the source row: only Telegram could have written it.
            stored_source = TELEGRAM_ID
        if stored_source is not None and stored_source != source:
            failure = _other_source(source)
        else:
            stored_limits = _stored(connection, LIMITS_KEY)
            if stored_limits is None and _holds_episodes(connection):
                # Made before the limits were pinned, so it cannot say which it was written under.
                failure = _other_limits(path, settings, source, None, limits)
            elif stored_limits is not None and stored_limits != limits:
                failure = _other_limits(path, settings, source, stored_limits, limits)
    except sqlite3.Error as error:
        raise _unavailable(path) from error
    if failure is None:
        stored_instance = _stored(connection, INSTANCE_KEY)
        if stored_instance is None:
            failure = _without_instance(settings)
        elif stored_instance != instance:
            failure = _other_instance(settings)
    if failure is None:
        failure = _before_catch_up(connection, settings)
    if failure is not None:
        connection.close()
        raise failure
    return Journal(connection, path, settings)


def _stored(connection: sqlite3.Connection, key: str) -> str | None:
    """A value of `meta`, or `None` when the journal holds no such key."""
    row = connection.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return None if row is None else str(row[0])


def _holds_episodes(connection: sqlite3.Connection) -> bool:
    found = connection.execute("SELECT EXISTS (SELECT 1 FROM episodes)").fetchone()
    return bool(found[0])


def _limits(settings: IngestSettings) -> str:
    """The three settings a plan is cut by, as the journal keeps them."""
    return (
        f"{settings.episode_max_messages}:{settings.episode_max_chars}"
        f":{settings.episode_max_gap_hours}"
    )


def _readable(limits: str) -> str:
    """The limits as an owner reads them; anything else, as the journal holds it."""
    parts = limits.split(":")
    if len(parts) != 3:
        return limits
    messages, chars, hours = parts
    return f"{messages} messages, {chars} characters, {hours} hours"


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _unavailable(path: Path) -> IngestError:
    return IngestError(
        "JOURNAL_UNAVAILABLE",
        "The ingest journal cannot be used",
        f"Check that {path} and its folder can be written, and that no other ingest run is open",
    )


def _changed(path: Path, settings: IngestSettings, source: str) -> IngestError:
    """`EXPORT_CHANGED`: the journal was made from another export of this source. A source with an instance names the catch-up, which adds what the newer export holds that is new; another source keeps what `sources` writes."""
    if source == TELEGRAM_ID:
        return IngestError(
            "EXPORT_CHANGED",
            "The journal belongs to another export",
            f"Remove {settings.journal_file} and {settings.graph_file} to start"
            " over, or run again with --catch-up to add what this export holds"
            " that is new",
        )
    return IngestError(
        "EXPORT_CHANGED",
        "The journal belongs to another export",
        _start_over(path, settings, source, "what changed"),
    )


def _without_instance(settings: IngestSettings) -> IngestError:
    """`INSTANCE_CHANGED`: the journal holds no account row, so it cannot be told from another account's. No account id is named."""
    return IngestError(
        "INSTANCE_CHANGED",
        "The journal does not say which account it was made from",
        f"Remove {settings.journal_file} and {settings.graph_file} to start over",
    )


def _other_instance(settings: IngestSettings) -> IngestError:
    """`INSTANCE_CHANGED`: the journal pins another account, which is never named."""
    return IngestError(
        "INSTANCE_CHANGED",
        "The journal belongs to another account",
        f"Remove {settings.journal_file} and {settings.graph_file} to start over",
    )


def _before_catch_up(
    connection: sqlite3.Connection | None, settings: IngestSettings
) -> IngestError | None:
    """`CATCH_UP_UNSUPPORTED` when a done row holds no ids, which a journal that was never migrated holds for every done row; `None` when every done row holds its ids."""
    if connection is None:
        return None
    column = connection.execute(
        "SELECT EXISTS (SELECT 1 FROM pragma_table_info('episodes')"
        " WHERE name = 'message_ids')"
    ).fetchone()
    if column[0]:
        missing = connection.execute(
            "SELECT EXISTS (SELECT 1 FROM episodes WHERE status = 'done'"
            " AND message_ids IS NULL)"
        ).fetchone()
    else:
        missing = connection.execute(
            "SELECT EXISTS (SELECT 1 FROM episodes WHERE status = 'done')"
        ).fetchone()
    if not missing[0]:
        return None
    return IngestError(
        "CATCH_UP_UNSUPPORTED",
        "The journal was made before catch-up existed, so it cannot say which"
        " messages it holds",
        f"Run the export it belongs to again without --catch-up to give its rows"
        f" their ids; to start over instead, remove {settings.journal_file} and"
        f" {settings.graph_file}",
    )


def _start_over(path: Path, settings: IngestSettings, source: str, changed: str) -> str:
    """How a refused run's hint says to start over. Telegram's names the journal and the graph to remove, as it always has. Another source's names its own journal alone: one graph holds every source, so there is no graph to remove, and catching up with the change is `incremental-ingest`'s."""
    if source != TELEGRAM_ID:
        return (
            f"Catching up with {changed} comes with incremental-ingest;"
            f" {path} belongs to what was ingested first"
        )
    return f"Remove {settings.journal_file} and {settings.graph_file} to start over"


def _other_source(source: str) -> IngestError:
    """`SOURCE_CHANGED`: the journal was made by another source. The hint names no graph, since one graph holds every source."""
    return IngestError(
        "SOURCE_CHANGED",
        "The journal belongs to another source",
        f"Point the journal setting at a file for {source} alone",
    )


def _other_limits(
    path: Path,
    settings: IngestSettings,
    source: str,
    written_under: str | None,
    limits: str,
) -> IngestError:
    """`LIMITS_CHANGED` (owner ruling 2026-12-23): the journal was written under other episode limits, or under ones it does not record."""
    under = (
        "limits it does not record"
        if written_under is None
        else _readable(written_under)
    )
    again = (
        ""
        if written_under is None
        else ", or run again with the limits the journal was written under"
    )
    start_over = _start_over(path, settings, source, "changed limits")
    return IngestError(
        "LIMITS_CHANGED",
        f"The journal was written under {under}, and this run's are {_readable(limits)}",
        start_over + again if source == TELEGRAM_ID else start_over,
    )
