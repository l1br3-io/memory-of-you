"""The command lines: `moy-backup` and `moy-restore` speak the envelope `moy-ingest` uses, a command that cannot begin leaves nothing behind, and a round trip on the real engine proves both. Every test works on directories it made itself."""

import sqlite3

import pytest
import relate

from memory_of_you.backup import cli as cli_module
from memory_of_you.backup import manifest as manifest_module
from memory_of_you.backup.cli import (
    COULD_NOT_START,
    MADE,
    REFUSED_OWN_RESULT,
    backup,
    restore,
)
from memory_of_you.backup.manifest import (
    IO,
    RESTORE_FILE,
    RESTORE_IO,
    UNSAFE_ENTRY,
    BackupError,
)
from tests.memory_of_you.backup.test_copy import SENTINEL


def test_a_setting_with_a_value_it_cannot_take_is_refused_with_the_field_named(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("MOY_EPISODE_MAX_MESSAGES", "not-a-number")

    assert backup([str(tmp_path / "backup")]) == 2

    err = capsys.readouterr().err
    assert err.startswith("moy-backup: ")
    assert "MOY_EPISODE_MAX_MESSAGES" in err
    assert "not-a-number" not in err
    assert not (tmp_path / "backup").exists()


def test_a_refusal_names_itself_and_carries_its_hint(tmp_path, capsys):
    assert backup([str(tmp_path / "backup")]) == 2

    err = capsys.readouterr().err
    assert err.startswith("moy-backup: ")
    assert "Hint: " in err
    assert not (tmp_path / "backup").exists()


def test_no_arguments_exits_2(capsys):
    with pytest.raises(SystemExit) as exit:
        backup([])

    assert exit.value.code == 2
    assert "destination" in capsys.readouterr().err


def test_a_missing_destination_argument_exits_2(capsys):
    with pytest.raises(SystemExit) as exit:
        backup(["--dry-run"])

    assert exit.value.code == 2
    assert "destination" in capsys.readouterr().err


@pytest.mark.parametrize(
    "command, called, arguments, code_of_a_run, code_of_the_pre_flight",
    [
        ("backup", "make_backup", lambda root: [str(root / "made")], IO, UNSAFE_ENTRY),
        (
            "restore",
            "restore_backup",
            lambda root: [str(root / "backup"), str(root / "into")],
            RESTORE_IO,
            RESTORE_FILE,
        ),
    ],
)
@pytest.mark.parametrize("began, expected", [(False, 2), (True, 1)])
def test_the_exit_code_follows_began_and_nothing_else(
    tmp_path,
    monkeypatch,
    command,
    called,
    arguments,
    code_of_a_run,
    code_of_the_pre_flight,
    began,
    expected,
):
    """For neither command does the code choose: a code that read as "the run began" until 2026-12-27 exits 2 when the run had not begun, and a code of the pre-flight exits 1 when it had."""
    (tmp_path / "data").mkdir()
    monkeypatch.setenv("MOY_DATA_DIR", str(tmp_path / "data"))
    code = code_of_the_pre_flight if began else code_of_a_run

    def refuse(*args):
        raise BackupError(code, "a message", "a hint", began=began)

    monkeypatch.setattr(cli_module, called, refuse)

    assert getattr(cli_module, command)(arguments(tmp_path)) == expected


def test_began_is_false_by_default_and_the_tuple_of_codes_has_left():
    """The three exit codes, and the flag that chooses between the last two."""
    assert BackupError(IO, "a message").began is False
    assert not hasattr(manifest_module, "BEGAN")
    assert (MADE, REFUSED_OWN_RESULT, COULD_NOT_START) == (0, 1, 2)


def a_real_data_directory(tmp_path, monkeypatch):
    """A data directory whose graph holds the sentinel in an episode and whose journal holds it in a row."""
    data = tmp_path / "data"
    data.mkdir()
    store = relate.connect(str(data / "graph.rl"))
    try:
        for uuid in ("one", "two", "three"):
            store.execute(
                f"CREATE (n:Episodic {{uuid: '{uuid}', content: 'the body holds {SENTINEL} for {uuid}'}})"
            )
        store.commit()
    finally:
        store.close()
    journal = sqlite3.connect(data / "ingest.db")
    try:
        journal.execute("CREATE TABLE progress (chat_id TEXT PRIMARY KEY, row TEXT)")
        journal.execute("INSERT INTO progress VALUES ('c1', ?)", (SENTINEL,))
        journal.commit()
    finally:
        journal.close()
    monkeypatch.setenv("MOY_DATA_DIR", str(data))
    return data


def test_a_round_trip_on_the_real_engine_keeps_the_count_and_hides_the_sentinel(
    tmp_path, monkeypatch, capsys, caplog
):
    """The whole module's sentinel: the graph's content and the journal's row reach no line of stdout, stderr or the captured log."""
    a_real_data_directory(tmp_path, monkeypatch)

    assert backup([str(tmp_path / "backup")]) == 0
    assert restore([str(tmp_path / "backup"), str(tmp_path / "into")]) == 0

    captured = capsys.readouterr()
    assert SENTINEL not in captured.out
    assert SENTINEL not in captured.err
    assert all(
        not record.name.startswith("memory_of_you.backup") for record in caplog.records
    )

    made = tmp_path / "into"
    manifest = (tmp_path / "backup" / "manifest.json").read_text(encoding="utf-8")
    assert '"episodes": 3' in manifest
    connection = relate.connect(str(made / "graph.rl"), read_only=True)
    try:
        counted = list(connection.execute("MATCH (n:Episodic) RETURN count(n)"))
    finally:
        connection.close()
    assert counted == [{"count(n)": 3}]
    reader = sqlite3.connect(made / "ingest.db")
    try:
        assert reader.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        reader.close()


def test_neither_command_writes_a_log_record_of_its_own(tmp_path, monkeypatch, caplog):
    a_real_data_directory(tmp_path, monkeypatch)

    assert backup([str(tmp_path / "backup")]) == 0
    assert restore([str(tmp_path / "backup"), str(tmp_path / "again")]) == 0

    assert all(
        not record.name.startswith("memory_of_you.backup") for record in caplog.records
    )
