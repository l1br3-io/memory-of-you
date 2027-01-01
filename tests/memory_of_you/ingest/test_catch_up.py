"""Premises 1 and 2 of `incremental-ingest` (SPEC-incremental-ingest.md, Testing strategy), pinned before any line of the module: SQLite adds a column in place to a journal of today's schema, and a journal a run has closed can be opened read-only, read, and left as it was."""

import hashlib
import sqlite3
import uuid
from collections.abc import Sequence
from pathlib import Path

import pytest

from memory_of_you.ingest import IngestSettings, open_journal
from memory_of_you.ingest.episodes import EPISODE_NAMESPACE, EpisodePlan, plan_chat
from memory_of_you.telegram_export import Chat, ChatKind, load_export
from tests.memory_of_you.telegram_export import fixtures

FINGERPRINT = "48213:1709628000000000000:1:1"

# The SCHEMA of today's journal.py, kept whole as a literal: the premise is
# about the schema the module inherits, so a later change to journal.py does
# not move what this test pins.
VERSION_ONE_SCHEMA = """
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

# The statement `record_episodes` writes today, run here as literal SQL on the
# migrated table.
TODAYS_INSERT = (
    "INSERT OR IGNORE INTO episodes (uuid, chat_id, name, start_ordinal,"
    " first_id, last_id, message_count, body_hash, status, updated_at)"
    " VALUES ('uuid-2', 123, 'telegram:123#1:2-2', 1, 2, 2, 1, 'hash',"
    " 'pending', '2026-12-24T00:00:00+00:00')"
)


def version_one_journal(journal_file: Path) -> sqlite3.Connection:
    """A journal of the literal version-one schema, with `schema_version` `"1"` in `meta` and one done row."""
    connection = sqlite3.connect(journal_file)
    connection.executescript(VERSION_ONE_SCHEMA)
    connection.execute("INSERT INTO meta (key, value) VALUES ('schema_version', '1')")
    connection.execute(
        "INSERT INTO episodes (uuid, chat_id, name, start_ordinal, first_id,"
        " last_id, message_count, body_hash, status, updated_at)"
        " VALUES ('uuid-1', 123, 'telegram:123#0:1-1', 0, 1, 1, 1, 'hash',"
        " 'done', '2026-12-24T00:00:00+00:00')"
    )
    connection.commit()
    return connection


def digest_of(journal_file: Path) -> str:
    """The journal file's bytes, hashed."""
    return hashlib.sha256(journal_file.read_bytes()).hexdigest()


def one_message_export(tmp_path: Path) -> Path:
    """A whole-account export of one chat holding one message, under `tmp_path/export`."""
    export_dir = tmp_path / "export"
    fixtures.write_document(
        export_dir,
        fixtures.whole_account_export(
            [
                fixtures.chat(
                    123,
                    "Work",
                    "private_supergroup",
                    [
                        fixtures.message(
                            1,
                            "1709628000",
                            "Anna",
                            "user7",
                            text=fixtures.TEXT_MARKER,
                        )
                    ],
                )
            ],
            user_id=6013,
        ),
    )
    return export_dir


# ---- Premise 1: a column can be added in place ----


def test_a_column_is_added_in_place_to_a_version_one_journal(tmp_path):
    connection = version_one_journal(tmp_path / "ingest.db")

    connection.execute("ALTER TABLE episodes ADD COLUMN message_ids TEXT")

    columns = [
        name
        for (name,) in connection.execute(
            "SELECT name FROM pragma_table_info('episodes')"
        )
    ]
    assert columns[-1] == "message_ids"
    row = connection.execute(
        "SELECT status, message_ids FROM episodes WHERE uuid = 'uuid-1'"
    ).fetchone()
    assert row == ("done", None)
    assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    # The statement `record_episodes` writes today, run as literal SQL on the
    # migrated table, still writes a row.
    connection.execute(TODAYS_INSERT)
    assert connection.execute(
        "SELECT message_ids FROM episodes WHERE uuid = 'uuid-2'"
    ).fetchone() == (None,)
    connection.close()


# ---- Premise 2: the read-only open ----


def test_a_closed_journal_reads_read_only_and_is_left_as_it_was(tmp_path):
    journal_file = tmp_path / "ingest.db"
    settings = IngestSettings(data_dir=tmp_path)
    with open_journal(settings, FINGERPRINT) as journal:
        export = load_export(one_message_export(tmp_path))
        (chat,) = export.chats
        plans = plan_chat(chat, export.messages(chat.id), settings)
        journal.record_episodes(plans)
        journal.mark_done(plans[0].uuid)

    # The last connection to close folded the WAL back.
    assert not (tmp_path / "ingest.db-wal").exists()
    assert not (tmp_path / "ingest.db-shm").exists()
    before = digest_of(journal_file)

    connection = sqlite3.connect(journal_file.as_uri() + "?mode=ro", uri=True)
    rows = connection.execute("SELECT * FROM episodes").fetchall()
    connection.close()

    assert len(rows) == 1
    assert digest_of(journal_file) == before
    wal = tmp_path / "ingest.db-wal"
    assert wal.is_file()
    assert wal.stat().st_size == 0
    assert (tmp_path / "ingest.db-shm").is_file()

    # The same open where no journal is raises, and no file is made there.
    absent = tmp_path / "absent.db"
    with pytest.raises(sqlite3.OperationalError):
        sqlite3.connect(absent.as_uri() + "?mode=ro", uri=True)
    assert not absent.exists()


# ---- Premise 3 rides on `test_telegram_digest.py`, which passes unedited. ----


# ---- The plan says which messages it holds ----


def minute_apart(count: int) -> list:
    """`count` message entries a minute apart, ids 1 to `count`."""
    return [
        fixtures.message(number, str(1709628000 + 60 * number), "Anna", "user7")
        for number in range(1, count + 1)
    ]


def loaded(tmp_path: Path, count: int) -> tuple[Sequence, IngestSettings]:
    """The messages of a synthetic export's one chat, in the stream the parser hands out, with the settings that cut two messages an episode."""
    export_dir = tmp_path / "export"
    fixtures.write_document(
        export_dir,
        fixtures.whole_account_export(
            [fixtures.chat(123, "Work", "private_supergroup", minute_apart(count))],
            user_id=6013,
        ),
    )
    export = load_export(export_dir)
    (chat,) = export.chats
    return export.messages(chat.id), IngestSettings(episode_max_messages=2)


def planned(
    chat: Chat, messages: Sequence, settings: IngestSettings, start: int | None = None
) -> list[EpisodePlan]:
    """The chat planned whole, or from `start` when one is given."""
    if start is None:
        return plan_chat(chat, messages, settings)
    return plan_chat(chat, messages, settings, start=start)


def test_every_plan_holds_the_ids_of_its_own_messages_in_order(tmp_path):
    chat = Chat(id=123, name="Work", kind=ChatKind.PRIVATE_SUPERGROUP)
    messages, settings = loaded(tmp_path, 5)

    plans = planned(chat, messages, settings)

    assert [plan.message_ids for plan in plans] == [(1, 2), (3, 4), (5,)]
    for plan in plans:
        assert plan.message_count == len(plan.message_ids)


def test_a_plan_made_with_start_counts_its_ordinals_names_and_uuids_from_it(tmp_path):
    chat = Chat(id=123, name="Work", kind=ChatKind.PRIVATE_SUPERGROUP)
    messages, settings = loaded(tmp_path, 3)

    plans = planned(chat, messages, settings, start=7)

    assert [plan.start_ordinal for plan in plans] == [7, 9]
    assert [plan.name for plan in plans] == ["telegram:123#7:1-2", "telegram:123#9:3-3"]
    for plan in plans:
        assert plan.uuid == str(uuid.uuid5(EPISODE_NAMESPACE, plan.name))
