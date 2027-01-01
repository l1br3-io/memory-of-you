"""Tests for `moy-ingest --catch-up`: the flag, the Catch-up line, the total of the last line, the exit codes and the hints, printed in process (SPEC-incremental-ingest.md, Testing strategy)."""

import os
import sqlite3
from pathlib import Path

import pytest

from memory_of_you.ingest import IngestSettings
from memory_of_you.ingest.cli import main
from memory_of_you.ingest.episodes import plan_chat
from memory_of_you.telegram_export import load_export
from tests.memory_of_you.ingest.test_catch_up_run import burst, chat_of
from tests.memory_of_you.ingest.test_cli import (
    pre_flight as cli_pre_flight,
)
from tests.memory_of_you.ingest.test_runner import read, two_chats, write_export
from tests.memory_of_you.telegram_export import fixtures

# The command line's own fixture, under the name its tests ask for it by.
pre_flight = cli_pre_flight

FIRST = 1709628000  # 2024-03-05T06:40:00Z
HEADER = "         Chat  Kind                Messages  Episodes  Done  Failed"


@pytest.fixture(autouse=True)
def data_dir_under_tmp_path(tmp_path, monkeypatch):
    """The data directory under `tmp_path`, and no MOY_* variable from the shell."""
    for name in list(os.environ):
        if name.startswith("MOY_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("MOY_DATA_DIR", str(tmp_path / "data"))


def assert_no_markers(captured) -> None:
    """This case's output holds no chat name, sender name, message text or account id."""
    for marker in (*fixtures.MARKERS, "user6013", "6013"):
        assert marker not in captured.out
        assert marker not in captured.err


def settings_in() -> IngestSettings:
    return IngestSettings()


def test_the_flag_is_on_the_command_line_with_its_help_text(tmp_path, capsys):
    export_dir = write_export(tmp_path, two_chats())

    with pytest.raises(SystemExit) as stopped:
        main([str(export_dir), "--help"])

    assert stopped.value.code == 0
    assert "add what the folder holds and the graph does not" in capsys.readouterr().out


def test_a_catch_up_with_a_dry_run_runs_no_pre_flight(tmp_path, capsys, pre_flight):
    export_dir = write_export(tmp_path, two_chats())

    assert main([str(export_dir), "--catch-up", "--dry-run"]) == 0

    assert pre_flight.calls == []
    assert capsys.readouterr().out.endswith(
        "Dry run: 52 messages in 4 episodes, nothing written\n"
    )


def test_a_dry_catch_up_reads_the_journal_and_leaves_the_side_files(
    tmp_path, capsys, pre_flight
):
    export_dir = write_export(tmp_path, chat_of(123, burst(10)))
    assert main([str(export_dir)]) == 0
    capsys.readouterr()
    journal_file = tmp_path / "data" / "ingest.db"
    rows_before = read(journal_file, "SELECT * FROM episodes")
    write_export(tmp_path, chat_of(123, burst(12)))

    assert main([str(export_dir), "--catch-up", "--dry-run"]) == 0

    captured = capsys.readouterr()
    assert captured.out.endswith(
        "          123  private_supergroup         2         1     0       0\n"
        "Catch-up: 2 new messages in 1 episodes; 10 already in the graph\n"
        "Dry run: 2 messages in 1 episodes, nothing written\n"
    )
    # Beside the journal an empty -wal and a -shm alone (decision 14), read
    # before this test's own read-write connection folds them away.
    assert (tmp_path / "data" / "ingest.db-wal").stat().st_size == 0
    assert (tmp_path / "data" / "ingest.db-shm").is_file()
    assert read(journal_file, "SELECT * FROM episodes") == rows_before
    assert_no_markers(captured)


def test_a_catch_up_prints_the_rows_the_catch_up_line_and_the_last_line(
    tmp_path, capsys, pre_flight
):
    export_dir = write_export(
        tmp_path, chat_of(123, burst(20, first=1)) + chat_of(-100, burst(20, first=100))
    )
    assert main([str(export_dir)]) == 0
    capsys.readouterr()
    write_export(
        tmp_path,
        chat_of(123, burst(22, first=1)) + chat_of(-100, burst(21, first=100)),
    )

    code = main([str(export_dir), "--catch-up"])

    assert code == 0
    captured = capsys.readouterr()
    assert captured.out == (
        f"{HEADER}\n"
        "          123  private_supergroup         2         1     1       0\n"
        "         -100  public_channel             1         1     1       0\n"
        "Catch-up: 3 new messages in 2 episodes; 40 already in the graph\n"
        "Reconciled: yes, 43 messages in 4 episodes\n"
    )
    assert_no_markers(captured)


def test_a_catch_up_counts_what_is_no_longer_in_the_export(
    tmp_path, capsys, pre_flight
):
    # Message 20 was deleted since; the newer export holds 21 and 22 new.
    export_dir = write_export(tmp_path, chat_of(123, burst(20, first=1)))
    assert main([str(export_dir)]) == 0
    capsys.readouterr()
    write_export(tmp_path, chat_of(123, burst(19, first=1) + burst(2, first=21)))

    code = main([str(export_dir), "--catch-up"])

    assert code == 0
    captured = capsys.readouterr()
    assert captured.out == (
        f"{HEADER}\n"
        "          123  private_supergroup         2         1     1       0\n"
        "Catch-up: 2 new messages in 1 episodes; 1 of them no longer in this"
        " export; 19 already in the graph\n"
        "Reconciled: yes, 21 messages in 2 episodes\n"
    )
    assert_no_markers(captured)


def test_a_second_export_with_nothing_new_shows_zeros_and_sends_nothing(
    tmp_path, capsys, pre_flight
):
    export_dir = write_export(tmp_path, two_chats())
    assert main([str(export_dir)]) == 0
    sent = list(pre_flight.graph.calls)
    capsys.readouterr()

    code = main([str(export_dir), "--catch-up"])

    assert code == 0
    captured = capsys.readouterr()
    assert captured.out == (
        f"{HEADER}\n"
        "          123  private_supergroup         0         0     0       0\n"
        "         -100  public_channel             0         0     0       0\n"
        "Catch-up: 0 new messages in 0 episodes; 52 already in the graph\n"
        "Reconciled: yes, 52 messages in 4 episodes\n"
    )
    assert pre_flight.graph.calls == sent
    assert_no_markers(captured)


def test_an_unreconciled_catch_up_s_total_is_the_export_s_count(
    tmp_path, capsys, pre_flight
):
    export_dir = write_export(tmp_path, chat_of(123, burst(20, first=1)))
    assert main([str(export_dir)]) == 0
    capsys.readouterr()
    write_export(tmp_path, chat_of(123, burst(22, first=1)))
    pre_flight.graph.failing = {_stretch_plan(export_dir, 20, 2).uuid}

    code = main([str(export_dir), "--catch-up"])

    assert code == 1
    captured = capsys.readouterr()
    assert captured.out.endswith(
        "          123  private_supergroup         2         1     0       1\n"
        "Catch-up: 2 new messages in 1 episodes; 20 already in the graph\n"
        "Reconciled: no, 20 of 22 messages\n"
    )
    assert_no_markers(captured)


def _stretch_plan(export_dir: Path, start: int, count: int):
    """The one stretch the catch-up at `export_dir` plans from `start`, with the name and uuid the run will take."""
    export = load_export(export_dir)
    (chat,) = export.chats
    (plan,) = plan_chat(
        chat,
        export.messages(chat.id)[start : start + count],
        IngestSettings(),
        start=start,
    )
    return plan


# ---- The refusals, each with its exit code and its hint ----


def test_an_export_that_says_no_account_exits_2(tmp_path, capsys, pre_flight):
    export_dir = write_export(tmp_path, chat_of(123, burst(3)))
    fixtures.write_document(
        export_dir,
        fixtures.whole_account_export(
            [
                {
                    "name": "Notes",
                    "type": "private_supergroup",
                    "id": 123,
                    "messages": burst(3),
                }
            ]
        ),
    )

    code = main([str(export_dir), "--catch-up"])

    assert code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "moy-ingest: This export does not say which account made it\n"
        "Hint: Export again with personal information selected\n"
    )
    assert_no_markers(captured)


def test_a_journal_of_another_account_exits_2_and_names_neither(
    tmp_path, capsys, pre_flight
):
    export_dir = write_export(tmp_path, chat_of(123, burst(3)))
    assert main([str(export_dir)]) == 0
    capsys.readouterr()
    journal_file = tmp_path / "data" / "ingest.db"
    writer = sqlite3.connect(journal_file, isolation_level=None)
    try:
        writer.execute(
            "UPDATE meta SET value = 'user999' WHERE key = 'source_instance'"
        )
    finally:
        writer.close()

    code = main([str(export_dir), "--catch-up"])

    assert code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "moy-ingest: The journal belongs to another account\n"
        f"Hint: Remove {tmp_path / 'data' / 'ingest.db'} and"
        f" {tmp_path / 'data' / 'graph.rl'} to start over\n"
    )
    assert_no_markers(captured)


def test_a_journal_that_says_no_account_exits_2(tmp_path, capsys, pre_flight):
    export_dir = write_export(tmp_path, chat_of(123, burst(3)))
    assert main([str(export_dir)]) == 0
    capsys.readouterr()
    journal_file = tmp_path / "data" / "ingest.db"
    writer = sqlite3.connect(journal_file, isolation_level=None)
    try:
        writer.execute("DELETE FROM meta WHERE key = 'source_instance'")
    finally:
        writer.close()

    code = main([str(export_dir), "--catch-up"])

    assert code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "moy-ingest: The journal does not say which account it was made from\n"
        f"Hint: Remove {tmp_path / 'data' / 'ingest.db'} and"
        f" {tmp_path / 'data' / 'graph.rl'} to start over\n"
    )
    assert_no_markers(captured)


def test_a_journal_whose_done_rows_hold_no_ids_exits_2_with_its_hint(
    tmp_path, capsys, pre_flight
):
    export_dir = write_export(tmp_path, chat_of(123, burst(3)))
    assert main([str(export_dir)]) == 0
    capsys.readouterr()
    journal_file = tmp_path / "data" / "ingest.db"
    writer = sqlite3.connect(journal_file, isolation_level=None)
    try:
        writer.execute("UPDATE episodes SET message_ids = NULL")
    finally:
        writer.close()

    code = main([str(export_dir), "--catch-up"])

    assert code == 2
    captured = capsys.readouterr()
    assert captured.err.splitlines() == [
        (
            "moy-ingest: The journal was made before catch-up existed, so it cannot"
            " say which messages it holds"
        ),
        (
            "Hint: Run the export it belongs to again without --catch-up to give"
            " its rows their ids; to start over instead, remove"
            f" {tmp_path / 'data' / 'ingest.db'} and"
            f" {tmp_path / 'data' / 'graph.rl'}"
        ),
    ]
    assert_no_markers(captured)


def test_a_colliding_name_exits_2(tmp_path, capsys, pre_flight):
    export_dir = write_export(tmp_path, chat_of(123, burst(10)))
    assert main([str(export_dir)]) == 0
    capsys.readouterr()
    write_export(tmp_path, chat_of(123, burst(12)))
    collision = _stretch_plan(export_dir, 10, 2)
    journal_file = tmp_path / "data" / "ingest.db"
    writer = sqlite3.connect(journal_file, isolation_level=None)
    try:
        writer.execute(
            "INSERT INTO episodes (uuid, chat_id, name, start_ordinal, first_id,"
            " last_id, message_count, body_hash, status, updated_at, message_ids)"
            " VALUES (?, 123, ?, 10, 11, 12, 2, 'hash', 'done',"
            " '2026-12-24T00:00:00+00:00', '[99]')",
            (collision.uuid, collision.name),
        )
    finally:
        writer.close()

    code = main([str(export_dir), "--catch-up"])

    assert code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "moy-ingest: An episode this export would add has the name of one already"
        " in the graph\n"
        f"Hint: Remove {tmp_path / 'data' / 'ingest.db'} and"
        f" {tmp_path / 'data' / 'graph.rl'} to start over\n"
    )
    assert_no_markers(captured)


# ---- Nothing personal in any case's output ----


def test_no_output_line_of_a_catch_up_carries_a_marker(
    tmp_path, capsys, caplog, pre_flight
):
    import logging

    export_dir = write_export(
        tmp_path,
        [fixtures.chat(123, fixtures.CHAT_MARKER, "private_supergroup", _marked(10))],
    )
    assert main([str(export_dir)]) == 0
    capsys.readouterr()
    write_export(
        tmp_path,
        [fixtures.chat(123, fixtures.CHAT_MARKER, "private_supergroup", _marked(12))],
    )
    pre_flight.graph.failing = {_stretch_plan(export_dir, 10, 2).uuid}
    caplog.set_level(logging.DEBUG)

    assert main([str(export_dir), "--catch-up"]) == 1

    captured = capsys.readouterr()
    # The markers were there to leak: each is in what the graph was given.
    assert all(
        marker in call.body
        for call in pre_flight.graph.calls
        for marker in fixtures.MARKERS
    )
    for marker in fixtures.MARKERS:
        assert marker not in caplog.text
        assert marker not in captured.out
        assert marker not in captured.err


def _marked(count: int) -> list:
    """`count` messages a minute apart, the sender's name and the text both markers."""
    return [
        fixtures.message(
            number,
            str(FIRST + number * 60),
            fixtures.SENDER_MARKER,
            "user7",
            text=fixtures.TEXT_MARKER,
        )
        for number in range(1, count + 1)
    ]
