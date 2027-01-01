"""Tests for memory_of_you.ingest.journal: one export's progress in SQLite, holding ids and hashes and nothing personal."""

import os
import sqlite3
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from memory_of_you.ingest import IngestError, IngestSettings, open_journal
from memory_of_you.ingest.episodes import EpisodePlan
from memory_of_you.ingest.journal import export_fingerprint
from memory_of_you.telegram_export import Chat, ChatKind, load_export
from tests.memory_of_you.telegram_export import fixtures

FINGERPRINT = "48213:1709628000000000000:2:40"
# Planted as a chat name and as an episode body: neither may reach the file.
WORK = Chat(id=123, name=fixtures.CHAT_MARKER, kind=ChatKind.PRIVATE_SUPERGROUP)
NOTES = Chat(id=-100, name="Notes", kind=ChatKind.PUBLIC_CHANNEL)
AT = datetime(2024, 3, 5, 14, 2, 11, tzinfo=UTC)
INSERT = (
    "INSERT INTO episodes (uuid, chat_id, name, start_ordinal, first_id, last_id,"
    " message_count, body_hash, status, updated_at)"
    " VALUES (?, 123, 'telegram:123#0:1-1', 0, 1, 1, 1, 'hash', ?,"
    " '2026-12-20T00:00:00+00:00')"
)


@pytest.fixture(autouse=True)
def no_moy_variables(monkeypatch):
    """No MOY_* variable leaks in from the shell."""
    for name in list(os.environ):
        if name.startswith("MOY_"):
            monkeypatch.delenv(name)


def settings_in(data_dir: Path, **overrides) -> IngestSettings:
    """The ingest settings for a data directory, everything else at its default unless `overrides` say otherwise."""
    return IngestSettings(data_dir=data_dir, **overrides)


def plan(number: int, chat_id: int = 123) -> EpisodePlan:
    """A planned episode of one message, by its number; its body holds the text marker."""
    return EpisodePlan(
        uuid=f"uuid-{number}",
        name=f"telegram:{chat_id}#{number}:{number}-{number}",
        chat_id=chat_id,
        start_ordinal=number,
        first_id=number,
        last_id=number,
        message_count=1,
        message_ids=(number,),
        body=fixtures.TEXT_MARKER,
        body_hash=f"hash-{number}",
        reference_time=AT,
        source_description=f"Telegram chat {chat_id}",
    )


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


def writer(journal_file: Path) -> sqlite3.Connection:
    """A second connection that writes, as if another run held the journal."""
    return sqlite3.connect(journal_file, isolation_level=None)


# ---- The schema ----


def test_a_journal_has_the_tables_and_columns_of_the_spec(tmp_path):
    with open_journal(settings_in(tmp_path), FINGERPRINT):
        pass

    journal_file = tmp_path / "ingest.db"
    tables = rows(
        journal_file,
        "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name",
    )
    assert tables == [("chats",), ("episodes",), ("meta",)]
    assert columns(journal_file, "meta") == ["key", "value"]
    assert columns(journal_file, "chats") == [
        "chat_id",
        "kind",
        "parsed_messages",
        "episodes",
    ]
    assert columns(journal_file, "episodes") == [
        "uuid",
        "chat_id",
        "name",
        "start_ordinal",
        "first_id",
        "last_id",
        "message_count",
        "body_hash",
        "status",
        "attempts",
        "last_error",
        "updated_at",
        "message_ids",
    ]


def test_the_status_column_accepts_only_pending_done_and_failed(tmp_path):
    with open_journal(settings_in(tmp_path), FINGERPRINT):
        pass

    other = writer(tmp_path / "ingest.db")
    other.executemany(
        INSERT, [(f"uuid-{status}", status) for status in ("pending", "done", "failed")]
    )
    with pytest.raises(sqlite3.IntegrityError):
        other.execute(INSERT, ("uuid-other", "other"))


def test_the_journal_runs_in_wal_mode_and_its_wal_file_sits_beside_the_database(
    tmp_path,
):
    with open_journal(settings_in(tmp_path), FINGERPRINT) as journal:
        journal.record_chat(WORK, 1, 1)

        assert rows(tmp_path / "ingest.db", "PRAGMA journal_mode") == [("wal",)]
        assert (tmp_path / "ingest.db-wal").is_file()


# ---- One export ----


def test_the_fingerprint_is_stored_in_meta_and_the_same_export_opens_again(tmp_path):
    with open_journal(settings_in(tmp_path), FINGERPRINT):
        pass

    assert rows(
        tmp_path / "ingest.db",
        "SELECT value FROM meta WHERE key = 'export_fingerprint'",
    ) == [(FINGERPRINT,)]
    with open_journal(settings_in(tmp_path), FINGERPRINT) as journal:
        journal.record_chat(WORK, 1, 1)


def test_another_export_s_fingerprint_is_refused_and_nothing_is_written(tmp_path):
    with open_journal(settings_in(tmp_path), FINGERPRINT):
        pass

    with pytest.raises(IngestError) as refused:
        open_journal(settings_in(tmp_path), "another")

    assert refused.value.code == "EXPORT_CHANGED"
    assert str(tmp_path / "ingest.db") in refused.value.hint
    assert str(tmp_path / "graph.rl") in refused.value.hint
    assert rows(
        tmp_path / "ingest.db",
        "SELECT value FROM meta WHERE key = 'export_fingerprint'",
    ) == [(FINGERPRINT,)]


def test_a_fingerprint_is_made_of_the_export_file_and_its_counts(tmp_path):
    fixtures.write_document(
        tmp_path,
        fixtures.whole_account_export(
            [
                fixtures.chat(
                    123,
                    "Work",
                    "private_supergroup",
                    [
                        fixtures.message(
                            1, "1709628000", "Anna", "user7", text=fixtures.TEXT_MARKER
                        )
                    ],
                )
            ]
        ),
    )
    export = load_export(tmp_path)
    result = tmp_path / "result.json"
    stat = result.stat()

    assert (
        export_fingerprint(tmp_path, export) == f"{stat.st_size}:{stat.st_mtime_ns}:1:1"
    )
    # The same export, read again, gives the same fingerprint.
    assert export_fingerprint(tmp_path, load_export(tmp_path)) == export_fingerprint(
        tmp_path, export
    )
    # A file written again later is another export, even with the same content.
    os.utime(result, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
    assert (
        export_fingerprint(tmp_path, export) != f"{stat.st_size}:{stat.st_mtime_ns}:1:1"
    )


# ---- The episode limits ----


def test_the_limits_are_stored_in_meta_and_the_same_limits_open_again(tmp_path):
    with open_journal(settings_in(tmp_path), FINGERPRINT):
        pass

    assert rows(
        tmp_path / "ingest.db",
        "SELECT value FROM meta WHERE key = 'episode_limits'",
    ) == [("20:4000:24",)]
    with open_journal(settings_in(tmp_path), FINGERPRINT) as journal:
        journal.record_chat(WORK, 1, 1)


def test_a_journal_written_under_other_episode_limits_is_refused_and_nothing_is_written(
    tmp_path,
):
    settings = settings_in(tmp_path)
    with open_journal(settings, FINGERPRINT):
        pass

    with pytest.raises(IngestError) as refused:
        open_journal(
            settings_in(
                tmp_path,
                episode_max_messages=10,
                episode_max_chars=2000,
                episode_max_gap_hours=6,
            ),
            FINGERPRINT,
        )

    assert refused.value.code == "LIMITS_CHANGED"
    assert refused.value.message == (
        "The journal was written under 20 messages, 4000 characters, 24 hours,"
        " and this run's are 10 messages, 2000 characters, 6 hours"
    )
    assert refused.value.hint == (
        f"Remove {tmp_path / 'ingest.db'} and {tmp_path / 'graph.rl'}"
        " to start over, or run again with the limits the journal was written under"
    )
    assert rows(
        tmp_path / "ingest.db",
        "SELECT value FROM meta WHERE key = 'episode_limits'",
    ) == [("20:4000:24",)]


@pytest.mark.parametrize(
    "limit", ["episode_max_messages", "episode_max_chars", "episode_max_gap_hours"]
)
def test_each_episode_limit_alone_keeps_the_journal_to_the_run_that_wrote_it(
    tmp_path, limit
):
    with open_journal(settings_in(tmp_path), FINGERPRINT):
        pass

    with pytest.raises(IngestError) as refused:
        open_journal(settings_in(tmp_path, **{limit: 1}), FINGERPRINT)

    assert refused.value.code == "LIMITS_CHANGED"


def test_a_setting_that_is_no_episode_limit_does_not_keep_the_journal_to_a_run(
    tmp_path,
):
    with open_journal(settings_in(tmp_path), FINGERPRINT):
        pass

    with open_journal(settings_in(tmp_path, max_attempts=5), FINGERPRINT) as journal:
        journal.record_chat(WORK, 1, 1)

    assert rows(
        tmp_path / "ingest.db",
        "SELECT value FROM meta WHERE key = 'episode_limits'",
    ) == [("20:4000:24",)]


def test_an_older_journal_with_no_episode_takes_the_run_s_limits(tmp_path):
    # A journal from before the limits were pinned: its row is removed by hand.
    with open_journal(settings_in(tmp_path), FINGERPRINT):
        pass
    older = writer(tmp_path / "ingest.db")
    older.execute("DELETE FROM meta WHERE key = 'episode_limits'")
    older.close()

    with open_journal(
        settings_in(tmp_path, episode_max_messages=10), FINGERPRINT
    ) as journal:
        journal.record_chat(WORK, 1, 1)

    assert rows(
        tmp_path / "ingest.db",
        "SELECT value FROM meta WHERE key = 'episode_limits'",
    ) == [("10:4000:24",)]


def test_an_older_journal_with_an_episode_is_refused(tmp_path):
    # It cannot say which limits it was written under.
    with open_journal(settings_in(tmp_path), FINGERPRINT) as journal:
        journal.record_episodes([plan(1)])
    older = writer(tmp_path / "ingest.db")
    older.execute("DELETE FROM meta WHERE key = 'episode_limits'")
    older.close()

    with pytest.raises(IngestError) as refused:
        open_journal(settings_in(tmp_path), FINGERPRINT)

    assert refused.value.code == "LIMITS_CHANGED"
    assert refused.value.message == (
        "The journal was written under limits it does not record,"
        " and this run's are 20 messages, 4000 characters, 24 hours"
    )
    assert refused.value.hint == (
        f"Remove {tmp_path / 'ingest.db'} and {tmp_path / 'graph.rl'} to start over"
    )


def test_a_journal_whose_limits_read_as_no_three_numbers_is_refused(tmp_path):
    # The journal file is a trust boundary: a row edited by hand is still refused.
    with open_journal(settings_in(tmp_path), FINGERPRINT) as journal:
        journal.record_episodes([plan(1)])
    by_hand = writer(tmp_path / "ingest.db")
    by_hand.execute("UPDATE meta SET value = 'edited' WHERE key = 'episode_limits'")
    by_hand.close()

    with pytest.raises(IngestError) as refused:
        open_journal(settings_in(tmp_path), FINGERPRINT)

    assert refused.value.code == "LIMITS_CHANGED"
    assert refused.value.message == (
        "The journal was written under edited,"
        " and this run's are 20 messages, 4000 characters, 24 hours"
    )


# ---- Recording ----


def test_chats_and_episodes_are_recorded_as_they_were_planned(tmp_path):
    with open_journal(settings_in(tmp_path), FINGERPRINT) as journal:
        journal.record_chat(WORK, parsed_messages=40, episodes=2)
        journal.record_chat(NOTES, parsed_messages=1, episodes=1)
        journal.record_episodes([plan(1), plan(2), plan(5, chat_id=-100)])

    journal_file = tmp_path / "ingest.db"
    assert rows(
        journal_file,
        "SELECT chat_id, kind, parsed_messages, episodes FROM chats ORDER BY chat_id",
    ) == [
        (-100, "public_channel", 1, 1),
        (123, "private_supergroup", 40, 2),
    ]
    recorded = rows(
        journal_file,
        "SELECT uuid, chat_id, name, start_ordinal, first_id, last_id, message_count,"
        " body_hash, status, attempts, last_error, updated_at FROM episodes ORDER BY uuid",
    )
    assert [row[:-1] for row in recorded] == [
        ("uuid-1", 123, "telegram:123#1:1-1", 1, 1, 1, 1, "hash-1", "pending", 0, None),
        ("uuid-2", 123, "telegram:123#2:2-2", 2, 2, 2, 1, "hash-2", "pending", 0, None),
        (
            "uuid-5",
            -100,
            "telegram:-100#5:5-5",
            5,
            5,
            5,
            1,
            "hash-5",
            "pending",
            0,
            None,
        ),
    ]
    for (stamp,) in rows(journal_file, "SELECT updated_at FROM episodes"):
        assert datetime.fromisoformat(stamp).utcoffset() is not None


def test_a_chat_is_recorded_up_to_date(tmp_path):
    with open_journal(settings_in(tmp_path), FINGERPRINT) as journal:
        journal.record_chat(WORK, parsed_messages=40, episodes=2)
        journal.record_chat(WORK, parsed_messages=41, episodes=3)

    assert rows(
        tmp_path / "ingest.db",
        "SELECT chat_id, kind, parsed_messages, episodes FROM chats",
    ) == [(123, "private_supergroup", 41, 3)]


def test_an_episode_already_in_the_journal_is_left_exactly_as_it_was(tmp_path):
    journal_file = tmp_path / "ingest.db"
    with open_journal(settings_in(tmp_path), FINGERPRINT) as journal:
        journal.record_episodes([plan(1), plan(2)])
    other = writer(journal_file)
    other.execute(
        "UPDATE episodes SET status = 'done', attempts = 3, last_error = 'E',"
        " updated_at = 'earlier' WHERE uuid = 'uuid-1'"
    )
    other.close()
    before = rows(journal_file, "SELECT * FROM episodes ORDER BY uuid")

    with open_journal(settings_in(tmp_path), FINGERPRINT) as journal:
        journal.record_episodes([plan(1), plan(2), plan(3)])

    after = rows(journal_file, "SELECT * FROM episodes ORDER BY uuid")
    assert after[:2] == before
    assert [row[0] for row in after] == ["uuid-1", "uuid-2", "uuid-3"]


def test_nothing_personal_is_written_into_the_journal_or_its_wal_file(tmp_path):
    with open_journal(settings_in(tmp_path), FINGERPRINT) as journal:
        journal.record_chat(WORK, 1, 1)
        journal.record_episodes([plan(1)])
        written = [
            (tmp_path / name).read_bytes() for name in ("ingest.db", "ingest.db-wal")
        ]

    for content in written:
        for marker in fixtures.MARKERS:
            assert marker.encode() not in content


# ---- Counts ----


def test_done_and_failed_counts_are_queries_over_episodes(tmp_path):
    journal_file = tmp_path / "ingest.db"
    with open_journal(settings_in(tmp_path), FINGERPRINT) as journal:
        journal.record_episodes(
            [plan(1), plan(2), plan(3), plan(4), plan(10, chat_id=-100)]
        )
        assert journal.counts(123) == (0, 0)

        # Another connection moves episodes on; the counts follow, since nothing is stored twice.
        other = writer(journal_file)
        other.execute(
            "UPDATE episodes SET status = 'done' WHERE uuid IN ('uuid-1', 'uuid-2')"
        )
        other.execute("UPDATE episodes SET status = 'failed' WHERE uuid = 'uuid-3'")
        other.close()
        assert journal.counts(123) == (2, 1)
        assert journal.counts(-100) == (0, 0)
        assert journal.counts(999) == (0, 0)


# ---- Marking done ----


def test_an_episode_marked_done_is_done_and_its_messages_count_under_its_chat(tmp_path):
    journal_file = tmp_path / "ingest.db"
    with open_journal(settings_in(tmp_path), FINGERPRINT) as journal:
        journal.record_episodes(
            [plan(1), replace(plan(2), message_count=20), plan(10, chat_id=-100)]
        )
        assert journal.done_messages() == {}

        journal.mark_done("uuid-2")
        journal.mark_done("uuid-10")

        assert journal.counts(123) == (1, 0)
        assert journal.counts(-100) == (1, 0)
        assert journal.done_messages() == {123: 20, -100: 1}

    assert rows(journal_file, "SELECT uuid, status FROM episodes ORDER BY uuid") == [
        ("uuid-1", "pending"),
        ("uuid-10", "done"),
        ("uuid-2", "done"),
    ]


# ---- Failing and trying again ----


def test_a_marked_failure_counts_one_attempt_more_and_keeps_only_the_error_code(
    tmp_path,
):
    with open_journal(settings_in(tmp_path), FINGERPRINT) as journal:
        journal.record_episodes([plan(1), plan(2)])
        assert journal.states() == {"uuid-1": ("pending", 0), "uuid-2": ("pending", 0)}

        journal.mark_failed("uuid-1", "GRAPH_WRITE_FAILED")
        journal.mark_failed("uuid-1", "GRAPH_WRITE_FAILED")

        assert journal.states() == {"uuid-1": ("failed", 2), "uuid-2": ("pending", 0)}
        assert journal.counts(123) == (0, 1)
    assert rows(
        tmp_path / "ingest.db",
        "SELECT status, attempts, last_error FROM episodes WHERE uuid = 'uuid-1'",
    ) == [("failed", 2, "GRAPH_WRITE_FAILED")]


def test_reset_failed_returns_every_failed_episode_to_pending_with_no_count_and_no_error(
    tmp_path,
):
    with open_journal(settings_in(tmp_path), FINGERPRINT) as journal:
        journal.record_episodes([plan(1), plan(2), plan(3)])
        journal.mark_done("uuid-3")
        journal.mark_failed("uuid-1", "E1")
        journal.mark_failed("uuid-2", "E2")
        journal.mark_failed("uuid-2", "E2")

        journal.reset_failed()

        assert journal.states() == {
            "uuid-1": ("pending", 0),
            "uuid-2": ("pending", 0),
            "uuid-3": ("done", 0),
        }


# ---- A journal that cannot be used ----


@pytest.mark.parametrize(
    "how",
    ["not-a-database", "parent-is-a-file", "read-only-directory"],
)
def test_a_journal_that_cannot_be_opened_raises_journal_unavailable(tmp_path, how):
    data_dir = tmp_path / "data"
    if how == "not-a-database":
        data_dir.mkdir()
        (data_dir / "ingest.db").write_text("not a database")
    elif how == "parent-is-a-file":
        data_dir.write_text("a file where the data directory should be")
    else:
        data_dir.mkdir()
        data_dir.chmod(0o555)
    try:
        with pytest.raises(IngestError) as refused:
            open_journal(settings_in(data_dir), FINGERPRINT)
    finally:
        if data_dir.is_dir():
            data_dir.chmod(0o755)

    assert refused.value.code == "JOURNAL_UNAVAILABLE"
    assert str(data_dir / "ingest.db") in refused.value.hint


def test_a_journal_that_cannot_be_written_raises_journal_unavailable(tmp_path):
    journal_file = tmp_path / "ingest.db"
    with open_journal(settings_in(tmp_path), FINGERPRINT) as journal:
        other = writer(journal_file)
        other.execute("BEGIN EXCLUSIVE")
        with pytest.raises(IngestError) as refused:
            journal.record_chat(WORK, 1, 1)
        other.execute("ROLLBACK")
        other.close()
        # It is usable again once the other connection lets go.
        journal.record_chat(WORK, 1, 1)

    assert refused.value.code == "JOURNAL_UNAVAILABLE"
    assert rows(journal_file, "SELECT parsed_messages FROM chats") == [(1,)]
