"""Tests of the journal of version two: the migration, the ids it stores and reads, `covered_ids`, `done_without_ids`, `forget_undone`, `done_episodes`, `EPISODE_COLLISION`, and `read_journal` (SPEC-incremental-ingest.md, Testing strategy)."""

import json
import sqlite3
from pathlib import Path

import pytest

from memory_of_you.ingest import IngestError, IngestSettings, open_journal
from memory_of_you.ingest.episodes import EpisodePlan, plan_chat
from memory_of_you.ingest.journal import Journal, read_journal
from tests.memory_of_you.ingest.test_catch_up import (
    AT,
    FINGERPRINT,
    export_of,
    rows,
    version_one_journal,
)
from tests.memory_of_you.telegram_export import fixtures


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
