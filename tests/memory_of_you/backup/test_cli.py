"""The command lines: `moy-backup` and `moy-restore` speak the envelope `moy-ingest` uses, a command that cannot begin leaves nothing behind, and a round trip on the real engine proves both. Every test works on directories it made itself."""

import json
import os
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
from memory_of_you.backup.restore import restore_backup
from memory_of_you.ingest import IngestSettings
from tests.memory_of_you.backup.test_copy import SENTINEL
from tests.memory_of_you.backup.test_manifest import a_backup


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


# An escape sequence a crafted backup can carry: it clears the screen and sets
# the window title of the terminal that prints it as it is.
SEQUENCE = "\x1b[2J\x1b]0;owned\x07"
AS_TEXT = "\\x1b[2J\\x1b]0;owned\\x07"


def test_an_escape_sequence_in_the_path_of_a_missing_file_is_printed_as_text(
    tmp_path, monkeypatch, capsys
):
    """The first test of the area (P7c1): the manifest is untrusted, and the path of a file it names was printed as it was."""
    backup_dir, manifest = a_backup(tmp_path)
    gone = f"gone{SEQUENCE}.txt"
    manifest["files"].append({"path": gone, "bytes": 1, "sha256": "0" * 64})
    (backup_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setenv("MOY_DATA_DIR", str(tmp_path / "data"))

    assert restore([str(backup_dir), str(tmp_path / "into")]) == 2

    err = capsys.readouterr().err
    assert f"gone{AS_TEXT}.txt is missing from the backup" in err
    assert "\x1b" not in err
    assert "\x07" not in err
    assert not (tmp_path / "into").exists()

    # The error object keeps the raw text.
    with pytest.raises(BackupError) as caught:
        restore_backup(IngestSettings(), backup_dir, tmp_path / "into")
    assert f"{gone} is missing from the backup" in caught.value.message


def test_an_escape_sequence_in_the_recorded_version_is_printed_as_text_and_the_restore_goes_on(
    tmp_path, monkeypatch, capsys
):
    """P7c2: the version note names what the manifest records, and a crafted version reached the terminal as it was."""
    a_real_data_directory(tmp_path, monkeypatch)
    assert backup([str(tmp_path / "backup")]) == 0
    manifest = json.loads(
        (tmp_path / "backup" / "manifest.json").read_text(encoding="utf-8")
    )
    manifest["versions"]["relate-db"] = f"0.0.0{SEQUENCE}"
    (tmp_path / "backup" / "manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    capsys.readouterr()

    assert restore([str(tmp_path / "backup"), str(tmp_path / "into")]) == 0

    err = capsys.readouterr().err
    assert f"made by relate-db 0.0.0{AS_TEXT}," in err
    assert "\x1b" not in err
    assert "\x07" not in err
    assert (tmp_path / "into" / "graph.rl").is_file()


@pytest.mark.parametrize(
    "command, arguments",
    [
        ("backup", lambda root: [str(root / "made")]),
        ("restore", lambda root: [str(root / "backup"), str(root / "into")]),
    ],
)
def test_every_message_and_hint_passes_through_the_one_escape(
    tmp_path, monkeypatch, capsys, command, arguments
):
    """Escaping happens where the commands print, so that no builder of a message has to remember."""
    (tmp_path / "data").mkdir()
    monkeypatch.setenv("MOY_DATA_DIR", str(tmp_path / "data"))
    seen: list[str] = []
    real = cli_module.escaped

    def escape(text):
        seen.append(text)
        return real(text)

    def refuse(*args):
        raise BackupError(IO, f"a {SEQUENCE} message", f"a {SEQUENCE} hint", began=True)

    monkeypatch.setattr(cli_module, "escaped", escape)
    monkeypatch.setattr(
        cli_module,
        "make_backup" if command == "backup" else "restore_backup",
        refuse,
    )

    assert getattr(cli_module, command)(arguments(tmp_path)) == 1

    assert seen == [f"a {SEQUENCE} message", f"a {SEQUENCE} hint"]
    assert (
        capsys.readouterr().err
        == f"moy-{command}: a {AS_TEXT} message\nHint: a {AS_TEXT} hint\n"
    )


def test_a_path_of_the_data_directory_is_escaped_as_well(tmp_path, monkeypatch, capsys):
    """A path is a string of the machine, not only of a manifest: the data directory does not exist, and its name is said escaped."""
    monkeypatch.setenv("MOY_DATA_DIR", str(tmp_path / f"da{SEQUENCE}ta"))

    assert backup([str(tmp_path / "backup")]) == 2

    err = capsys.readouterr().err
    assert f"da{AS_TEXT}ta does not exist" in err
    assert "\x1b" not in err


def test_the_warning_of_the_modes_names_its_path_escaped(tmp_path, monkeypatch, capsys):
    """The one line of stderr a made backup prints names the destination: it goes through the same escape."""
    a_real_data_directory(tmp_path, monkeypatch)
    real_rename = os.rename

    def rename_then_open(source, target):
        real_rename(source, target)
        os.chmod(target, 0o755)

    monkeypatch.setattr(manifest_module.os, "rename", rename_then_open)
    made = tmp_path / f"back{SEQUENCE}up"

    assert backup([str(made)]) == 0

    err = capsys.readouterr().err
    assert f"the private modes at {tmp_path / f'back{AS_TEXT}up'}," in err
    assert "\x1b" not in err


@pytest.mark.parametrize(
    "raw, as_text",
    [
        (SEQUENCE, AS_TEXT),
        ("a\nb", "a\\x0ab"),
        (
            "caf\u00e9 \u65e5\u672c\u8a9e \u0627\u0644\u0639\u0631\u0628\u064a\u0629",
            "caf\u00e9 \u65e5\u672c\u8a9e \u0627\u0644\u0639\u0631\u0628\u064a\u0629",
        ),
        ("plain", "plain"),
        ("", ""),
        ("\u00a0", "\\xa0"),
        ("\u2028", "\\u2028"),
        ("\U000e0001", "\\U000e0001"),
        ("\x7f", "\\x7f"),
    ],
)
def test_the_escape_prints_what_is_not_printable_in_its_hexadecimal_form(raw, as_text):
    """A newline is escaped, so one refusal stays one line; letters of any script pass as they are."""
    assert manifest_module.escaped(raw) == as_text
    assert manifest_module.escaped(raw).isprintable()
