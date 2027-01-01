"""Tests of `incremental-ingest`: the premises pinned first (SPEC-incremental-ingest.md, Testing strategy), then the plan's ids, the journal's schema of version two with its migration, the ids it stores and reads, and `read_journal`."""

import hashlib
import json
import sqlite3
import uuid
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

import pytest

from memory_of_you.ingest import IngestError, IngestSettings, open_journal
from memory_of_you.ingest.catch_up import Uncovered, split_chat
from memory_of_you.ingest.episodes import EPISODE_NAMESPACE, EpisodePlan, plan_chat
from memory_of_you.ingest.journal import Journal, read_journal
from memory_of_you.ingest.sources import TELEGRAM, telegram_instance
from memory_of_you.telegram_export import (
    Chat,
    ChatKind,
    Message,
    MessageKind,
    load_export,
)
from tests.memory_of_you.fakes.source import SAMPLE
from tests.memory_of_you.telegram_export import fixtures

FINGERPRINT = "48213:1709628000000000000:1:1"
AT = datetime(2024, 3, 5, 14, 2, 11, tzinfo=UTC)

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


# ---- The journal says which messages the graph holds ----


def rows(journal_file: Path, sql: str) -> list[tuple]:
    """What a second connection reads from the journal file."""
    reader = sqlite3.connect(journal_file)
    try:
        return reader.execute(sql).fetchall()
    finally:
        reader.close()


def columns(journal_file: Path, table: str) -> list[str]:
    """The column names of one table, in their order."""
    return [
        name
        for (name,) in rows(
            journal_file, f"SELECT name FROM pragma_table_info('{table}')"
        )
    ]


def row_plan(number: int, chat_id: int = 123) -> EpisodePlan:
    """A planned episode of one message, by its number, built by hand."""
    return EpisodePlan(
        uuid=f"uuid-{number}",
        name=f"telegram:{chat_id}#{number}:{number}-{number}",
        chat_id=chat_id,
        start_ordinal=number,
        first_id=number,
        last_id=number,
        message_count=1,
        message_ids=(number,),
        body="body",
        body_hash=f"hash-{number}",
        reference_time=AT,
        source_description=f"Telegram chat {chat_id}",
    )


def export_of(tmp_path: Path, chats: list):
    """A synthetic whole-account export of `chats`, loaded as the canonical stream."""
    export_dir = tmp_path / "export"
    fixtures.write_document(
        export_dir, fixtures.whole_account_export(chats, user_id=6013)
    )
    return load_export(export_dir)


def version_one_journal_with_its_meta(
    journal_file: Path, fingerprint: str
) -> sqlite3.Connection:
    """A journal of the literal version-one schema, with the meta rows a run of that build wrote: the source, the fingerprint and the default limits."""
    connection = version_one_journal(journal_file)
    connection.executemany(
        "INSERT INTO meta (key, value) VALUES (?, ?)",
        [
            ("source", "telegram"),
            ("export_fingerprint", fingerprint),
            ("episode_limits", "20:4000:24"),
        ],
    )
    connection.commit()
    return connection


def test_a_version_one_journal_gains_its_column_and_reads_version_two_when_a_run_opens_it(
    tmp_path,
):
    journal_file = tmp_path / "ingest.db"
    version_one_journal_with_its_meta(journal_file, FINGERPRINT)
    settings = IngestSettings(data_dir=tmp_path)

    with open_journal(settings, FINGERPRINT):
        pass

    assert columns(journal_file, "episodes")[-1] == "message_ids"
    assert rows(
        journal_file, "SELECT value FROM meta WHERE key = 'schema_version'"
    ) == [("2",)]
    assert rows(journal_file, "SELECT uuid, status, message_ids FROM episodes") == [
        ("uuid-1", "done", None)
    ]


def test_the_ids_are_stored_as_json_text_and_read_back_found_equal_in_order(tmp_path):
    chats = [
        fixtures.chat(
            123,
            "Work",
            "private_supergroup",
            [
                fixtures.message(-1000000000, "1709628000", "Anna", "user7", text="a"),
                fixtures.message(0, "1709628100", "Anna", "user7", text="b"),
            ],
        ),
        fixtures.chat(
            -100,
            "Notes",
            "public_channel",
            [
                fixtures.message(n, str(1709628000 + 60 * n), "Bea", "user8", text="c")
                for n in range(1, 21)
            ],
        ),
    ]
    export = export_of(tmp_path, chats)
    settings = IngestSettings(data_dir=tmp_path)
    with open_journal(settings, FINGERPRINT, "telegram", instance="user7") as journal:
        plans = [
            plan
            for chat in export.chats
            for plan in plan_chat(chat, export.messages(chat.id), settings)
        ]
        journal.record_episodes(plans)
        for plan in plans:
            journal.mark_done(plan.uuid)

    journal_file = tmp_path / "ingest.db"
    held = {
        chat_id: json.loads(ids)
        for chat_id, ids in rows(
            journal_file, "SELECT chat_id, message_ids FROM episodes"
        )
    }
    assert held[123] == [-1000000000, 0]
    assert held[-100] == list(range(1, 21))
    with read_journal(settings, instance="user7") as journal:
        assert journal.covered_ids() == {
            123: {-1000000000: 1, 0: 1},
            -100: {n: 1 for n in range(1, 21)},
        }


def test_the_coverage_counts_a_repeated_id_twice_and_done_rows_only(tmp_path):
    entries = [
        fixtures.message(5, "1709628000", "Anna", "user7", text="first"),
        fixtures.message(5, "1709628100", "Anna", "user7", text="second"),
        fixtures.message(6, "1709628200", "Anna", "user7", text="third"),
    ]
    export = export_of(
        tmp_path, [fixtures.chat(123, "Work", "private_supergroup", entries)]
    )
    settings = IngestSettings(data_dir=tmp_path)
    with open_journal(settings, FINGERPRINT, "telegram", instance="user7") as journal:
        (plan,) = plan_chat(export.chats[0], export.messages(123), settings)
        journal.record_episodes([plan])
        journal.mark_done(plan.uuid)
        pending = row_plan(9)
        journal.record_episodes([pending])

    with read_journal(settings, instance="user7") as journal:
        assert journal.covered_ids() == {123: {5: 2, 6: 1}}


def test_covered_ids_is_empty_and_done_without_ids_counts_on_a_journal_never_migrated(
    tmp_path,
):
    journal_file = tmp_path / "ingest.db"
    connection = version_one_journal(journal_file)
    journal = Journal(connection, journal_file, IngestSettings(data_dir=tmp_path))

    assert journal.covered_ids() == {}
    assert journal.done_without_ids() == 1
    connection.close()


def test_done_without_ids_counts_the_done_rows_that_hold_none(tmp_path):
    settings = IngestSettings(data_dir=tmp_path)
    with open_journal(settings, FINGERPRINT) as journal:
        journal.record_episodes([row_plan(1), row_plan(2)])
        journal.mark_done("uuid-1")

    journal_file = tmp_path / "ingest.db"
    by_hand = sqlite3.connect(journal_file, isolation_level=None)
    try:
        by_hand.execute("UPDATE episodes SET message_ids = NULL WHERE uuid = 'uuid-1'")
    finally:
        by_hand.close()

    with open_journal(settings, FINGERPRINT) as journal:
        assert journal.done_without_ids() == 1


def test_forget_undone_removes_pending_and_failed_rows_and_leaves_the_done_one(
    tmp_path,
):
    settings = IngestSettings(data_dir=tmp_path)
    with open_journal(settings, FINGERPRINT) as journal:
        journal.record_episodes([row_plan(1), row_plan(2), row_plan(3)])
        journal.mark_done("uuid-1")
        journal.mark_failed("uuid-2", "GRAPH_WRITE_FAILED")

        journal.forget_undone()

    assert rows(tmp_path / "ingest.db", "SELECT uuid, status FROM episodes") == [
        ("uuid-1", "done")
    ]


def test_done_episodes_counts_the_done_rows_of_the_chats_named(tmp_path):
    settings = IngestSettings(data_dir=tmp_path)
    with open_journal(settings, FINGERPRINT) as journal:
        journal.record_episodes(
            [row_plan(1), row_plan(2), row_plan(3, chat_id=-100), row_plan(4)]
        )
        journal.mark_done("uuid-1")
        journal.mark_failed("uuid-2", "E")
        journal.mark_done("uuid-3")

        assert journal.done_episodes([123]) == 1
        assert journal.done_episodes([123, -100]) == 2
        assert journal.done_episodes([]) == 0
        assert journal.done_episodes([999]) == 0


def test_a_row_that_holds_no_ids_takes_the_plan_s(tmp_path):
    settings = IngestSettings(data_dir=tmp_path)
    with open_journal(settings, FINGERPRINT) as journal:
        journal.record_episodes([row_plan(1)])

    journal_file = tmp_path / "ingest.db"
    by_hand = sqlite3.connect(journal_file, isolation_level=None)
    try:
        by_hand.execute("UPDATE episodes SET message_ids = NULL WHERE uuid = 'uuid-1'")
    finally:
        by_hand.close()
    before = rows(journal_file, "SELECT * FROM episodes")

    with open_journal(settings, FINGERPRINT) as journal:
        journal.record_episodes([row_plan(1)])

    after = rows(journal_file, "SELECT * FROM episodes")
    assert json.loads(after[0][-1]) == [1]
    assert after[0][:-1] == before[0][:-1]


def test_a_row_that_holds_other_ids_stops_the_run_with_episode_collision(tmp_path):
    settings = IngestSettings(data_dir=tmp_path)
    with open_journal(settings, FINGERPRINT) as journal:
        journal.record_episodes([row_plan(1)])

    journal_file = tmp_path / "ingest.db"
    by_hand = sqlite3.connect(journal_file, isolation_level=None)
    try:
        by_hand.execute(
            "UPDATE episodes SET message_ids = '[9, 9]' WHERE uuid = 'uuid-1'"
        )
    finally:
        by_hand.close()
    before = rows(journal_file, "SELECT * FROM episodes")

    with (
        open_journal(settings, FINGERPRINT) as journal,
        pytest.raises(IngestError) as stopped,
    ):
        journal.record_episodes([row_plan(1), row_plan(2)])

    assert stopped.value.code == "EPISODE_COLLISION"
    assert stopped.value.message == (
        "An episode this export would add has the name of one already in the graph"
    )
    assert stopped.value.hint == (
        f"Remove {settings.journal_file} and {settings.graph_file} to start over"
    )
    # The check sits inside the insert's transaction: nothing of the call is recorded.
    assert rows(journal_file, "SELECT * FROM episodes") == before


def test_read_journal_names_no_journal_when_none_is_there(tmp_path):
    assert read_journal(IngestSettings(data_dir=tmp_path)) is None


def test_read_journal_opens_a_journal_read_only_and_refuses_a_write(tmp_path):
    settings = IngestSettings(data_dir=tmp_path)
    with open_journal(settings, FINGERPRINT, "telegram", instance="user7") as journal:
        journal.record_episodes([row_plan(1)])

    with read_journal(settings, instance="user7") as journal:
        assert journal.states() == {"uuid-1": ("pending", 0)}
        with pytest.raises(IngestError) as refused:
            journal.record_episodes([row_plan(2)])

    assert refused.value.code == "JOURNAL_UNAVAILABLE"
    with read_journal(settings, instance="user7") as journal:
        assert journal.states() == {"uuid-1": ("pending", 0)}


def test_read_journal_refuses_another_source_and_other_limits(tmp_path):
    # One journal file, pointed at by its setting, so both sources name the same file.
    settings = IngestSettings(data_dir=tmp_path, journal_path=tmp_path / "one.db")
    with open_journal(settings, FINGERPRINT):
        pass

    with pytest.raises(IngestError) as refused:
        read_journal(settings, "sample")
    assert refused.value.code == "SOURCE_CHANGED"

    with pytest.raises(IngestError) as refused:
        read_journal(
            IngestSettings(
                data_dir=tmp_path,
                journal_path=tmp_path / "one.db",
                episode_max_messages=10,
            )
        )
    assert refused.value.code == "LIMITS_CHANGED"


# ---- The journal pins the account, and a catch-up opens it ----


def meta(journal_file: Path) -> dict[str, str]:
    """The journal's `meta` rows, as a second connection reads them."""
    return {
        key: value for key, value in rows(journal_file, "SELECT key, value FROM meta")
    }


def open_done_journal(settings: IngestSettings, fingerprint: str) -> None:
    """A journal of one done episode and one failed one, written by an open with the instance row."""
    with open_journal(settings, fingerprint, "telegram", instance="user7") as journal:
        journal.record_episodes([row_plan(1), row_plan(2)])
        journal.mark_done("uuid-1")
        journal.mark_failed("uuid-2", "GRAPH_WRITE_FAILED")


def test_telegram_s_instance_is_the_owner_s_id_and_none_without_it(tmp_path):
    export = export_of(
        tmp_path, [fixtures.chat(123, "Work", "private_supergroup", minute_apart(1))]
    )
    assert telegram_instance(tmp_path / "export", export) == "user6013"
    assert TELEGRAM.instance is telegram_instance

    plain = tmp_path / "plain"
    fixtures.write_document(
        plain,
        fixtures.whole_account_export(
            [fixtures.chat(123, "Work", "private_supergroup", minute_apart(1))]
        ),
    )
    assert telegram_instance(plain, load_export(plain)) is None
    assert SAMPLE.instance is None


def test_a_plain_run_writes_the_instance_once_and_never_compares_it(tmp_path):
    settings = IngestSettings(data_dir=tmp_path)
    with open_journal(settings, FINGERPRINT, "telegram", instance="user7"):
        pass
    assert meta(tmp_path / "ingest.db")["source_instance"] == "user7"

    # Another open with another value is not compared: the row is written once.
    with open_journal(settings, FINGERPRINT, "telegram", instance="user8") as journal:
        journal.record_episodes([row_plan(3)])
    assert meta(tmp_path / "ingest.db")["source_instance"] == "user7"

    # An export that says no account writes no row.
    without = IngestSettings(data_dir=tmp_path, journal_path=tmp_path / "two.db")
    with open_journal(without, FINGERPRINT, "telegram", instance=None):
        pass
    assert "source_instance" not in meta(tmp_path / "two.db")


def test_a_catch_up_takes_the_new_fingerprint_and_forgets_the_undone_rows(tmp_path):
    settings = IngestSettings(data_dir=tmp_path)
    open_done_journal(settings, FINGERPRINT)

    with open_journal(settings, "later", "telegram", instance="user7", catch_up=True):
        pass

    journal_file = tmp_path / "ingest.db"
    assert meta(journal_file)["export_fingerprint"] == "later"
    assert rows(journal_file, "SELECT uuid, status FROM episodes") == [
        ("uuid-1", "done")
    ]


def test_a_catch_up_refuses_an_export_that_says_no_account_before_any_journal(tmp_path):
    settings = IngestSettings(data_dir=tmp_path)

    with pytest.raises(IngestError) as refused:
        open_journal(settings, FINGERPRINT, "telegram", catch_up=True)

    assert refused.value.code == "INSTANCE_CHANGED"
    assert refused.value.message == "This export does not say which account made it"
    assert refused.value.hint == "Export again with personal information selected"
    assert not (tmp_path / "ingest.db").exists()


def test_a_catch_up_refuses_a_journal_that_says_no_account(tmp_path):
    settings = IngestSettings(data_dir=tmp_path)
    with open_journal(settings, FINGERPRINT, "telegram", instance=None) as journal:
        journal.record_episodes([row_plan(1)])
    before = rows(tmp_path / "ingest.db", "SELECT * FROM episodes")

    with pytest.raises(IngestError) as refused:
        open_journal(settings, FINGERPRINT, "telegram", instance="user7", catch_up=True)

    assert refused.value.code == "INSTANCE_CHANGED"
    assert refused.value.message == (
        "The journal does not say which account it was made from"
    )
    assert refused.value.hint == (
        f"Remove {settings.journal_file} and {settings.graph_file} to start over"
    )
    assert rows(tmp_path / "ingest.db", "SELECT * FROM episodes") == before


def test_a_catch_up_refuses_a_journal_of_another_account(tmp_path):
    settings = IngestSettings(data_dir=tmp_path)
    open_done_journal(settings, FINGERPRINT)

    with pytest.raises(IngestError) as refused:
        open_journal(settings, "later", "telegram", instance="user9", catch_up=True)

    assert refused.value.code == "INSTANCE_CHANGED"
    assert refused.value.message == "The journal belongs to another account"
    assert refused.value.hint == (
        f"Remove {settings.journal_file} and {settings.graph_file} to start over"
    )
    assert meta(tmp_path / "ingest.db")["export_fingerprint"] == FINGERPRINT


def test_a_catch_up_refuses_a_journal_whose_done_rows_hold_no_ids(tmp_path):
    settings = IngestSettings(data_dir=tmp_path)
    open_done_journal(settings, FINGERPRINT)
    by_hand = sqlite3.connect(tmp_path / "ingest.db", isolation_level=None)
    try:
        by_hand.execute("UPDATE episodes SET message_ids = NULL WHERE uuid = 'uuid-1'")
    finally:
        by_hand.close()

    with pytest.raises(IngestError) as refused:
        open_journal(settings, FINGERPRINT, "telegram", instance="user7", catch_up=True)

    assert refused.value.code == "CATCH_UP_UNSUPPORTED"
    assert refused.value.message == (
        "The journal was made before catch-up existed, so it cannot say which"
        " messages it holds"
    )
    assert refused.value.hint == (
        "Run the export it belongs to again without --catch-up to give its rows"
        " their ids; to start over instead, remove"
        f" {settings.journal_file} and {settings.graph_file}"
    )


def test_read_journal_makes_the_catch_up_checks(tmp_path):
    settings = IngestSettings(data_dir=tmp_path)
    open_done_journal(settings, FINGERPRINT)

    with read_journal(settings, instance="user7") as journal:
        assert journal.states() == {"uuid-1": ("done", 0), "uuid-2": ("failed", 1)}

    with pytest.raises(IngestError) as refused:
        read_journal(settings, instance="user9")
    assert refused.value.code == "INSTANCE_CHANGED"
    assert refused.value.message == "The journal belongs to another account"

    # A journal of an export that said no account holds no row, so no read can
    # tell it from another account's.
    without = IngestSettings(data_dir=tmp_path, journal_path=tmp_path / "two.db")
    with open_journal(without, FINGERPRINT, "telegram", instance=None):
        pass
    with pytest.raises(IngestError) as refused:
        read_journal(without, instance="user7")
    assert refused.value.code == "INSTANCE_CHANGED"
    assert refused.value.message == (
        "The journal does not say which account it was made from"
    )


def test_read_journal_refuses_a_journal_whose_done_rows_hold_no_ids(tmp_path):
    settings = IngestSettings(data_dir=tmp_path)
    open_done_journal(settings, FINGERPRINT)
    by_hand = sqlite3.connect(tmp_path / "ingest.db", isolation_level=None)
    try:
        by_hand.execute("UPDATE episodes SET message_ids = NULL WHERE uuid = 'uuid-1'")
    finally:
        by_hand.close()

    with pytest.raises(IngestError) as refused:
        read_journal(settings, instance="user7")

    assert refused.value.code == "CATCH_UP_UNSUPPORTED"


def test_read_journal_refuses_a_journal_that_was_never_migrated(tmp_path):
    # The literal version-one schema, with the meta rows of a run that wrote the
    # instance row: every done row is without ids, so the last check refuses it.
    journal_file = tmp_path / "ingest.db"
    connection = version_one_journal_with_its_meta(journal_file, FINGERPRINT)
    connection.executemany(
        "INSERT INTO meta (key, value) VALUES (?, ?)",
        [("source_instance", "user7")],
    )
    connection.commit()
    connection.close()
    settings = IngestSettings(data_dir=tmp_path)

    with pytest.raises(IngestError) as refused:
        read_journal(settings, instance="user7")

    assert refused.value.code == "CATCH_UP_UNSUPPORTED"


# ---- A chat is split into what is new ----


def entry(message_id: int) -> Message:
    """A timed message of one id: `split_chat` reads ids alone."""
    return Message(
        chat_id=123,
        id=message_id,
        at=AT,
        kind=MessageKind.MESSAGE,
        sender_id="user7",
        sender="Anna",
        is_mine=False,
        text="x",
        reply_to=None,
        edited_at=None,
        forwarded_from=None,
        media_type=None,
    )


def split(ids: list[int], covered: dict[int, int]) -> Uncovered:
    """The stream of `ids` split against `covered`."""
    return split_chat([entry(id_) for id_ in ids], Counter(covered))


def starts_of(uncovered: Uncovered) -> list[tuple[int, tuple[int, ...]]]:
    """Each run as its start ordinal and its ids, in order."""
    return [
        (run.start, tuple(message.id for message in run.messages))
        for run in uncovered.runs
    ]


def test_a_stretch_at_the_start_in_the_middle_and_at_the_end():
    assert starts_of(split([1, 2, 3], {3: 1})) == [(0, (1, 2))]
    assert starts_of(split([1, 2, 3], {1: 1, 3: 1})) == [(1, (2,))]
    assert starts_of(split([1, 2, 3], {1: 1})) == [(1, (2, 3))]


def test_two_stretches_come_back_in_order_with_their_ordinals():
    uncovered = split([1, 2, 3, 4, 5], {2: 1, 4: 1})

    assert starts_of(uncovered) == [(0, (1,)), (2, (3,)), (4, (5,))]
    assert (uncovered.covered_here, uncovered.gone) == (2, 0)


def test_a_chat_with_nothing_new_and_a_chat_all_new():
    assert split([1, 2, 3], {1: 1, 2: 1, 3: 1}).runs == ()
    assert starts_of(split([1, 2, 3], {})) == [(0, (1, 2, 3))]


def test_a_covered_id_the_export_holds_three_times_leaves_two_to_add():
    assert starts_of(split([5, 5, 5], {5: 1})) == [(1, (5, 5))]
    assert starts_of(split([5, 5, 5], {5: 2})) == [(2, (5,))]
    assert split([5, 5, 5], {5: 3}).runs == ()


def test_gone_and_covered_here():
    uncovered = split([1], {9: 2})

    assert (uncovered.covered_here, uncovered.gone) == (0, 2)
    assert starts_of(uncovered) == [(0, (1,))]
    # A repeated id covered once leaves the second occurrence new, counted once.
    repeated = split([7, 7], {7: 1})
    assert (repeated.covered_here, repeated.gone) == (1, 0)


def test_the_counter_given_is_not_changed():
    covered = Counter({1: 1, 2: 1})

    split([2, 3], covered)

    assert covered == Counter({1: 1, 2: 1})
