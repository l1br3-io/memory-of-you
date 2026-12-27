"""The restore's destination and command line: nothing is written before the whole backup is checked, and a refusal leaves the destination absent. Every test works on directories it made itself."""

from collections import namedtuple
from pathlib import Path

import pytest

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
