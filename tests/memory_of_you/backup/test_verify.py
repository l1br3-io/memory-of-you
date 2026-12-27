"""The verification passes, on the real engine: the store copy is opened read-only and counted, the journal copy answers `ok`, and only then is the copy named a backup and given its manifest. Every test works on directories it made itself."""

import hashlib
import json
import os
import shutil
import sqlite3
from pathlib import Path
from platform import python_version

import relate

from memory_of_you.backup import copy as copy_module
from memory_of_you.backup import verify as verify_module
from memory_of_you.backup.cli import backup
from memory_of_you.ingest import IngestSettings

VERSIONS = {
    "memory-of-you": "0.1.0",
    "relate-db": "1.0.1",
    "graphiti-core": "1.0.1",
    "python": python_version(),
}


def real_sources(tmp_path, with_journal=True, **overrides) -> IngestSettings:
    """A data directory whose graph is a real store of three Episodic nodes and whose journal is a real SQLite database."""
    data = tmp_path / "data"
    data.mkdir(parents=True, exist_ok=True)
    store = relate.connect(str(data / "graph.rl"))
    try:
        for uuid in ("one", "two", "three"):
            store.execute(
                f"CREATE (n:Episodic {{uuid: '{uuid}', content: 'body {uuid}'}})"
            )
        store.commit()
    finally:
        store.close()
    if with_journal:
        journal = sqlite3.connect(data / "ingest.db")
        try:
            journal.execute(
                "CREATE TABLE progress (chat_id TEXT PRIMARY KEY, last_id INTEGER)"
            )
            journal.execute("INSERT INTO progress VALUES ('c1', 42)")
            journal.commit()
        finally:
            journal.close()
    return IngestSettings(data_dir=data, **overrides)


def destination(tmp_path) -> Path:
    """The destination the tests aim at: beside the data directory, never inside it."""
    return tmp_path / "backup"


def backed_up(monkeypatch, tmp_path, settings, destination_path) -> int:
    """One command-line backup of this data directory, by its exit code."""
    monkeypatch.setenv("MOY_DATA_DIR", str(settings.data_dir))
    return backup([str(destination_path)])


def manifest_of(made: Path) -> dict:
    """The manifest the backup wrote, read back as the data it is."""
    return json.loads((made / "manifest.json").read_text(encoding="utf-8"))


def fake_engine(monkeypatch, spoils) -> None:
    """The real engine, and the fake's own act during the pass, on the partial directory."""
    real = relate.connect

    def connect(database, *args, **kwargs):
        connection = real(database, *args, **kwargs)
        spoils(Path(database).parent)
        return connection

    monkeypatch.setattr(verify_module.relate, "connect", connect)


def test_a_backup_of_a_real_store_and_journal_is_made_and_named(
    tmp_path, monkeypatch, capsys
):
    settings = real_sources(tmp_path)

    assert backed_up(monkeypatch, tmp_path, settings, destination(tmp_path)) == 0

    made = destination(tmp_path)
    manifest = manifest_of(made)
    assert manifest["format"] == 1
    assert manifest["made"].endswith("+00:00")
    assert manifest["versions"] == VERSIONS
    assert manifest["episodes"] == 3
    assert manifest["graph"] == "graph.rl"
    assert manifest["journal"] == "ingest.db"
    assert [entry["path"] for entry in manifest["files"]] == [
        "graph.rl",
        "ingest.db",
    ]
    for entry in manifest["files"]:
        source = (settings.data_dir / entry["path"]).read_bytes()
        assert entry["bytes"] == len(source)
        assert entry["sha256"] == hashlib.sha256(source).hexdigest()
    assert not (made / ".check").exists()

    captured = capsys.readouterr()
    assert captured.out == (f"Backup made: 2 files, 3 episodes, 0.0 MiB in {made}\n")
    assert "Warning" not in captured.err

    connection = relate.connect(str(made / "graph.rl"), read_only=True)
    try:
        counted = list(connection.execute("MATCH (n:Episodic) RETURN count(n)"))
    finally:
        connection.close()
    assert counted == [{"count(n)": 3}]


def test_api_token_is_in_neither_the_copy_nor_the_manifest(tmp_path, monkeypatch):
    settings = real_sources(tmp_path)
    (settings.data_dir / "api-token").write_bytes(b"a token is never in a backup")

    assert backed_up(monkeypatch, tmp_path, settings, destination(tmp_path)) == 0

    made = destination(tmp_path)
    assert [entry["path"] for entry in manifest_of(made)["files"]] == [
        "graph.rl",
        "ingest.db",
    ]
    assert not (made / "api-token").exists()


def test_a_backup_without_a_journal_names_it_null_in_the_manifest(
    tmp_path, monkeypatch
):
    settings = real_sources(tmp_path, with_journal=False)

    assert backed_up(monkeypatch, tmp_path, settings, destination(tmp_path)) == 0

    manifest = manifest_of(destination(tmp_path))
    assert manifest["journal"] is None
    assert manifest["episodes"] == 3


def test_the_engine_that_cannot_open_the_copy_is_named_by_class_only(
    tmp_path, monkeypatch, capsys
):
    data = tmp_path / "data"
    data.mkdir()
    (data / "graph.rl").write_bytes(b"plain bytes")
    monkeypatch.setenv("MOY_DATA_DIR", str(data))

    def refusing(*args, **kwargs):
        raise relate.OperationalError(
            "storage error: .rl file_pages outside physical file"
        )

    monkeypatch.setattr(verify_module.relate, "connect", refusing)

    assert backup([str(destination(tmp_path))]) == 1

    err = capsys.readouterr().err
    assert "OperationalError" in err
    assert "storage error" not in err
    assert not destination(tmp_path).exists()


def test_a_file_the_engine_adds_is_removed_and_the_backup_goes_on(
    tmp_path, monkeypatch
):
    settings = real_sources(tmp_path)

    def adds(partial):
        (partial / "engine-made").write_bytes(b"bookkeeping")

    fake_engine(monkeypatch, adds)

    assert backed_up(monkeypatch, tmp_path, settings, destination(tmp_path)) == 0
    assert not (destination(tmp_path) / "engine-made").exists()


def test_a_file_that_vanishes_during_the_engine_pass_refuses(tmp_path, monkeypatch):
    settings = real_sources(tmp_path)

    def removes(partial):
        (partial / "ingest.db").unlink()

    fake_engine(monkeypatch, removes)

    assert backed_up(monkeypatch, tmp_path, settings, destination(tmp_path)) == 1
    assert not destination(tmp_path).exists()


def test_a_file_that_changes_during_the_engine_pass_is_refused(tmp_path, monkeypatch):
    settings = real_sources(tmp_path)

    def appends(partial):
        with (partial / "ingest.db").open("ab") as handle:
            handle.write(b"changed while verified")

    fake_engine(monkeypatch, appends)

    assert backed_up(monkeypatch, tmp_path, settings, destination(tmp_path)) == 1
    assert not destination(tmp_path).exists()


def test_a_journal_whose_copy_fails_the_check_is_exit_1(tmp_path, monkeypatch, capsys):
    settings = real_sources(tmp_path)
    real_copyfile = shutil.copyfile

    def corrupts(source, target):
        real_copyfile(source, target)
        if ".check" in Path(target).parts:
            with open(target, "r+b") as handle:
                handle.write(b"not a database")

    monkeypatch.setattr(verify_module.shutil, "copyfile", corrupts)

    assert backed_up(monkeypatch, tmp_path, settings, destination(tmp_path)) == 1

    err = capsys.readouterr().err
    assert "integrity check" in err
    assert not destination(tmp_path).exists()


def test_a_live_wal_journal_travels_with_its_siblings(tmp_path, monkeypatch):
    settings = real_sources(tmp_path)
    journal = sqlite3.connect(settings.data_dir / "ingest.db", timeout=1)
    journal.execute("PRAGMA journal_mode = WAL")
    journal.execute("INSERT INTO progress VALUES ('c2', 43)")
    journal.commit()
    holder = sqlite3.connect(settings.data_dir / "ingest.db", timeout=1)
    holder.execute("SELECT 1").fetchone()
    try:
        assert backed_up(monkeypatch, tmp_path, settings, destination(tmp_path)) == 0
    finally:
        journal.close()
        holder.close()

    paths = [entry["path"] for entry in manifest_of(destination(tmp_path))["files"]]
    assert "ingest.db-wal" in paths
    assert "ingest.db-shm" in paths


def test_when_the_modes_do_not_survive_one_line_warns(tmp_path, monkeypatch, capsys):
    settings = real_sources(tmp_path)
    made = destination(tmp_path)
    real_stat = os.stat

    def fake_stat(path, *args, **kwargs):
        found = real_stat(path, *args, **kwargs)
        if Path(path) == made:
            return os.stat_result((0o100644, *tuple(found)[1:]))
        return found

    monkeypatch.setattr(copy_module.os, "stat", fake_stat)

    assert backed_up(monkeypatch, tmp_path, settings, made) == 0

    err = capsys.readouterr().err
    assert err.count("\n") == 1
    assert "private modes" in err
    assert made.exists()
