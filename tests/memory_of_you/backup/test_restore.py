"""The restore's destination, its command line, and its writing half: nothing is written before the whole backup is checked, what is written is verified, and a refusal leaves nothing behind. Every test works on directories it made itself."""

import json
import shutil
import sqlite3
import stat
from collections import namedtuple
from pathlib import Path

import pytest
import relate

from memory_of_you.backup import verify as verify_module
from memory_of_you.backup.cli import restore
from memory_of_you.backup.manifest import SPACE_MARGIN_BYTES, BackupError
from memory_of_you.backup.restore import restore_backup
from memory_of_you.ingest import IngestSettings
from tests.memory_of_you.backup.test_manifest import a_backup


def into(tmp_path: Path) -> Path:
    """The destination the tests aim at: beside the backup, never inside it."""
    return tmp_path / "into"


def refused(settings, backup: Path, destination: Path | None) -> BackupError:
    with pytest.raises(BackupError) as caught:
        restore_backup(settings, backup, destination)
    return caught.value


def test_an_existing_destination_is_refused_and_untouched(tmp_path):
    backup, _ = a_backup(tmp_path)
    existing = into(tmp_path)
    existing.mkdir()
    (existing / "kept.txt").write_bytes(b"mine")

    settings = IngestSettings(data_dir=tmp_path / "data")
    error = refused(settings, backup, existing)

    assert error.code == "RESTORE_DESTINATION"
    assert (existing / "kept.txt").read_bytes() == b"mine"


def test_an_existing_destination_file_is_refused_and_untouched(tmp_path):
    backup, _ = a_backup(tmp_path)
    existing = into(tmp_path)
    existing.write_bytes(b"mine")

    settings = IngestSettings(data_dir=tmp_path / "data")
    error = refused(settings, backup, existing)

    assert error.code == "RESTORE_DESTINATION"
    assert existing.read_bytes() == b"mine"


def test_a_destination_whose_parent_is_missing_is_refused(tmp_path):
    backup, _ = a_backup(tmp_path)
    settings = IngestSettings(data_dir=tmp_path / "data")

    error = refused(settings, backup, tmp_path / "no-such-parent" / "into")

    assert error.code == "RESTORE_DESTINATION"


def test_a_leftover_partial_is_refused_and_untouched(tmp_path):
    backup, _ = a_backup(tmp_path)
    partial = into(tmp_path).with_name("into.partial")
    partial.mkdir()
    (partial / "kept").write_bytes(b"from an earlier run")
    settings = IngestSettings(data_dir=tmp_path / "data")

    error = refused(settings, backup, into(tmp_path))

    assert error.code == "RESTORE_DESTINATION"
    assert (partial / "kept").read_bytes() == b"from an earlier run"


def test_a_restore_into_the_data_directory_with_a_source_outside_is_refused(
    tmp_path,
):
    backup, _ = a_backup(tmp_path)
    outside = tmp_path / "outside.db"
    outside.write_bytes(b"journal bytes")
    settings = IngestSettings(data_dir=tmp_path / "data", journal_path=outside)

    error = refused(settings, backup, None)

    assert error.code == "RESTORE_DESTINATION"
    assert not (tmp_path / "data").exists()


def test_space_below_the_manifest_total_plus_the_margin_is_refused(
    tmp_path, monkeypatch
):
    backup, manifest = a_backup(tmp_path)
    required = sum(entry["bytes"] for entry in manifest["files"]) + SPACE_MARGIN_BYTES
    usage = namedtuple("usage", "total used free")

    def fake_disk_usage(path):
        return usage(total=10**9, used=0, free=required - 1)

    monkeypatch.setattr(
        "memory_of_you.backup.restore.shutil.disk_usage", fake_disk_usage
    )
    settings = IngestSettings(data_dir=tmp_path / "data")

    error = refused(settings, backup, into(tmp_path))

    assert error.code == "RESTORE_NO_SPACE"
    assert str(required) in error.message
    assert str(required - 1) in error.message
    assert not into(tmp_path).exists()


def test_no_arguments_and_a_missing_backup_argument_exit_2(capsys):
    with pytest.raises(SystemExit) as exit:
        restore([])

    assert exit.value.code == 2
    assert "backup" in capsys.readouterr().err

    with pytest.raises(SystemExit) as exit:
        restore(["--nope"])

    assert exit.value.code == 2


def test_a_refusal_names_itself_as_a_restore(tmp_path, capsys):
    backup, _ = a_backup(tmp_path)
    existing = into(tmp_path)
    existing.mkdir()

    assert restore([str(backup), str(existing)]) == 2

    err = capsys.readouterr().err
    assert err.startswith("moy-restore: ")
    assert not list(existing.iterdir())


def real_backup(tmp_path, monkeypatch, capsys=None) -> Path:
    """A backup of a real store of three Episodic nodes and a real journal, made by the command itself.

    The backup's own report line is not the test's subject, so a test that
    reads the captured output hands its capsys in and it is consumed here.
    """
    from tests.memory_of_you.backup.test_verify import real_sources

    settings = real_sources(tmp_path)
    monkeypatch.setenv("MOY_DATA_DIR", str(settings.data_dir))
    backup_cli = tmp_path / "backup"

    from memory_of_you.backup.cli import backup

    assert backup([str(backup_cli)]) == 0
    if capsys is not None:
        capsys.readouterr()
    return backup_cli


def test_a_backup_of_a_real_store_restores_all_or_nothing(
    tmp_path, monkeypatch, capsys
):
    backup = real_backup(tmp_path, monkeypatch, capsys)

    assert restore([str(backup), str(into(tmp_path))]) == 0

    made = into(tmp_path)
    assert stat.S_IMODE(made.stat().st_mode) == 0o700
    assert stat.S_IMODE((made / "graph.rl").stat().st_mode) == 0o600
    assert not (made / "manifest.json").exists()
    assert not into(tmp_path).with_name("into.partial").exists()
    captured = capsys.readouterr()
    assert captured.out == f"Restored: 2 files, 3 episodes into {made}\n"
    assert captured.err == ""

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


def test_a_manifest_whose_episode_count_was_edited_is_exit_1(
    tmp_path, monkeypatch, capsys
):
    backup = real_backup(tmp_path, monkeypatch)
    manifest = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))
    manifest["episodes"] = 9
    (backup / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    assert restore([str(backup), str(into(tmp_path))]) == 1

    assert not into(tmp_path).exists()
    assert not into(tmp_path).with_name("into.partial").exists()


def test_a_graph_that_cannot_be_restored_is_exit_1_and_leaves_nothing(
    tmp_path, monkeypatch
):
    backup, _ = a_backup(tmp_path)

    assert restore([str(backup), str(into(tmp_path))]) == 1

    assert not into(tmp_path).exists()
    assert not into(tmp_path).with_name("into.partial").exists()


def test_a_journal_that_fails_its_check_on_restore_is_exit_1(
    tmp_path, monkeypatch, capsys
):
    backup = real_backup(tmp_path, monkeypatch)
    real_copyfile = shutil.copyfile

    def corrupts(source, target):
        real_copyfile(source, target)
        if any(part.startswith(".check-") for part in Path(target).parts):
            with open(target, "r+b") as handle:
                handle.write(b"not a database")

    monkeypatch.setattr(verify_module.shutil, "copyfile", corrupts)

    assert restore([str(backup), str(into(tmp_path))]) == 1

    assert "integrity check" in capsys.readouterr().err
    assert not into(tmp_path).exists()


def test_a_relate_db_version_apart_is_named_and_the_restore_goes_on(
    tmp_path, monkeypatch, capsys
):
    backup = real_backup(tmp_path, monkeypatch)
    manifest = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))
    manifest["versions"]["relate-db"] = "9.9.9"
    (backup / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    assert restore([str(backup), str(into(tmp_path))]) == 0

    err = capsys.readouterr().err
    assert "9.9.9" in err and "1.0.1" in err
    assert "just serve" in err
    assert into(tmp_path).exists()


def test_with_no_into_the_data_directory_is_restored(tmp_path, monkeypatch, capsys):
    backup = real_backup(tmp_path, monkeypatch, capsys)
    monkeypatch.setenv("MOY_DATA_DIR", str(tmp_path / "restored-data"))

    assert restore([str(backup)]) == 0

    made = tmp_path / "restored-data"
    assert (made / "graph.rl").is_file()
    assert (made / "ingest.db").is_file()
    assert capsys.readouterr().out == f"Restored: 2 files, 3 episodes into {made}\n"
