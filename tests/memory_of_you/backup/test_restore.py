"""The restore's destination, its command line, and its writing half: nothing is written before the whole backup is checked, what is written is verified, and a refusal leaves nothing behind. Every test works on directories it made itself."""

import hashlib
import json
import shutil
import sqlite3
import stat
from pathlib import Path

import pytest
import relate

from memory_of_you.backup import verify as verify_module
from memory_of_you.backup.cli import restore
from memory_of_you.backup.copy import make_backup
from memory_of_you.backup.manifest import SPACE_MARGIN_BYTES, BackupError
from memory_of_you.backup.restore import restore_backup
from memory_of_you.ingest import IngestSettings
from tests.memory_of_you.backup.test_copy import (
    a_free_space_of,
    hold_a_wal_journal_open,
    record_durability,
    snapshot,
    stub_engine,
)
from tests.memory_of_you.backup.test_manifest import a_backup
from tests.memory_of_you.backup.test_verify import real_sources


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


def second_copy_of(manifest: dict) -> int:
    """The bytes of the manifest's journal, and of the `-wal` and `-shm` siblings it travelled with."""
    journal = manifest["journal"]
    names = {journal, f"{journal}-wal", f"{journal}-shm"}
    return sum(row["bytes"] for row in manifest["files"] if row["path"] in names)


@pytest.mark.parametrize(
    "live_wal", [False, True], ids=["journal", "journal-and-siblings"]
)
def test_space_below_the_manifest_total_the_journal_s_second_copy_and_the_margin_is_refused(
    tmp_path, monkeypatch, live_wal
):
    """Amendment A4 on the restore: the journal pass copies the journal a second time here too, and the count did not know it."""
    settings = real_sources(tmp_path)
    release = hold_a_wal_journal_open(settings.data_dir) if live_wal else lambda: None
    made = tmp_path / "backup"
    try:
        make_backup(settings, made)
    finally:
        release()
    manifest = json.loads((made / "manifest.json").read_text(encoding="utf-8"))
    second = second_copy_of(manifest)
    assert second > 0
    assert ("ingest.db-wal" in {row["path"] for row in manifest["files"]}) is live_wal
    required = (
        sum(row["bytes"] for row in manifest["files"]) + second + SPACE_MARGIN_BYTES
    )
    free = {"bytes": required - 1}
    a_free_space_of(monkeypatch, free)

    error = refused(settings, made, into(tmp_path))

    assert error.code == "RESTORE_NO_SPACE"
    assert error.began is False
    assert (
        error.message
        == f"The destination needs {required} bytes free, and {required - 1} are"
    )
    assert not into(tmp_path).exists()
    assert not into(tmp_path).with_name("into.partial").exists()

    # With exactly that much room, the restore is made.
    free["bytes"] = required
    restore_backup(settings, made, into(tmp_path))
    assert (into(tmp_path) / "graph.rl").is_file()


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


def test_a_destination_under_a_git_entry_is_refused_before_anything_is_written(
    tmp_path, monkeypatch, capsys
):
    """The first test of the area (P11a): a backup refuses a destination under a `.git` entry, since a repository is one `git add` from taking the graph, and a restore went there."""
    backup = real_backup(tmp_path, monkeypatch, capsys)
    (tmp_path / ".git").mkdir()
    target = into(tmp_path)
    monkeypatch.setenv("MOY_DATA_DIR", str(tmp_path / "data"))
    before = snapshot(backup)

    assert restore([str(backup), str(target)]) == 2

    err = capsys.readouterr().err
    assert err.startswith(
        "moy-restore: A .git entry sits at or above the destination's parent ("
    )
    # The hint says why.
    assert (
        "Hint: A restore holds the whole graph, and a repository is one `git add` "
        "from taking it; choose a destination outside any repository\n"
    ) in err
    assert not target.exists()
    assert not target.with_name("into.partial").exists()
    assert snapshot(backup) == before

    (tmp_path / "a" / "b").mkdir(parents=True)
    deeper = tmp_path / "a" / "b" / "into"
    assert restore([str(backup), str(deeper)]) == 2
    assert not deeper.exists()

    error = refused(IngestSettings(), backup, target)
    assert error.code == "RESTORE_DESTINATION"
    assert error.began is False


def test_the_data_directory_under_a_git_entry_is_the_one_exception(
    tmp_path, monkeypatch, capsys
):
    """The data directory usually sits inside the checkout, under the repository's `.git`, which the repository's `.gitignore` ignores: a restore into it goes on, as today."""
    backup = real_backup(tmp_path, monkeypatch, capsys)
    checkout = tmp_path / "checkout"
    (checkout / ".git").mkdir(parents=True)
    data = checkout / "data"
    monkeypatch.setenv("MOY_DATA_DIR", str(data))

    assert restore([str(backup)]) == 0

    assert (data / "graph.rl").is_file()


def test_a_destination_inside_the_backup_directory_is_refused_and_the_backup_untouched(
    tmp_path, monkeypatch, capsys
):
    """P11b: `into` inside the backup directory, which would then hold what was restored from it."""
    backup = real_backup(tmp_path, monkeypatch, capsys)
    monkeypatch.setenv("MOY_DATA_DIR", str(tmp_path / "data"))
    target = backup / "restored"
    before = snapshot(backup)

    assert restore([str(backup), str(target)]) == 2

    err = capsys.readouterr().err
    assert err.startswith(
        f"moy-restore: The destination {target} lies inside the backup directory"
    )
    assert not target.exists()
    assert snapshot(backup) == before


def a_nested_backup(tmp_path, monkeypatch) -> Path:
    """A backup the restore takes all the way, with a file under two directories: the engine counts nothing."""
    monkeypatch.setenv("MOY_DATA_DIR", str(tmp_path / "data"))
    stub_engine(monkeypatch)
    backup, manifest = a_backup(tmp_path, episodes=0)
    nested = {"sub/deep/note.txt": b"note", "other/x.txt": b"x"}
    for path, content in nested.items():
        (backup / path).parent.mkdir(parents=True, exist_ok=True)
        (backup / path).write_bytes(content)
        manifest["files"].append(
            {
                "path": path,
                "bytes": len(content),
                "sha256": hashlib.sha256(content).hexdigest(),
            }
        )
    (backup / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return backup


def test_a_restore_syncs_every_directory_before_its_rename_and_the_parent_after(
    tmp_path, monkeypatch
):
    """Amendment A7 on the restore: what a backup does before and after its rename."""
    backup = a_nested_backup(tmp_path, monkeypatch)
    seen = record_durability(monkeypatch)

    assert restore([str(backup), str(into(tmp_path))]) == 0

    target = into(tmp_path)
    partial = target.with_name("into.partial")
    synced = seen["events"]
    under = [
        path
        for kind, path in synced
        if kind == "sync"
        and path in seen["directories"]
        and (path == partial or path.is_relative_to(partial))
    ]
    # Deepest first, then the partial directory itself, all before the rename.
    assert under == [
        partial / "sub" / "deep",
        partial / "other",
        partial / "sub",
        partial,
    ]
    renamed = synced.index(("rename", target))
    assert ("sync", tmp_path) not in synced[:renamed]
    # The destination's parent after it.
    assert synced[renamed + 1 :] == [("sync", tmp_path)]
    assert (target / "sub" / "deep" / "note.txt").read_bytes() == b"note"


def test_a_restore_checks_every_listed_journal_again_as_it_checks_the_first(
    tmp_path, monkeypatch
):
    """A restore checks each journal of `journals` again, as it checks the configured one: one that fails refuses the restore with its file named."""
    from tests.memory_of_you.backup.test_verify import two_journals

    settings = two_journals(tmp_path, monkeypatch)
    made = tmp_path / "backup"
    make_backup(settings, made)
    manifest = json.loads((made / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["journals"] == ["ingest-sample.db"]
    real_copyfile = shutil.copyfile

    def corrupts(source, target):
        real_copyfile(source, target)
        if (
            any(part.startswith(".check-") for part in Path(target).parts)
            and Path(source).name == "ingest-sample.db"
        ):
            with open(target, "r+b") as handle:
                handle.write(b"not a database")

    monkeypatch.setattr(verify_module.shutil, "copyfile", corrupts)

    error = refused(settings, made, into(tmp_path))

    assert error.code == "RESTORE_VERIFY_FAILED"
    assert "ingest-sample.db" in error.message
    assert not into(tmp_path).exists()
