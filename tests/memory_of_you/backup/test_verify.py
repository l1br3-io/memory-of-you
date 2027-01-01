"""The verification passes, on the real engine: the store copy is opened read-only and counted, the journal copy answers `ok`, and only then is the copy named a backup and given its manifest. Every test works on directories it made itself."""

import hashlib
import json
import os
import shutil
import sqlite3
import stat
from pathlib import Path
from platform import python_version

import pytest
import relate

from memory_of_you.backup import copy as copy_module
from memory_of_you.backup import manifest as manifest_module
from memory_of_you.backup import verify as verify_module
from memory_of_you.backup.cli import backup
from memory_of_you.backup.copy import make_backup
from memory_of_you.backup.manifest import BackupError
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


ENGINE_TEXT = "the engine broke on engine-secret-9e1c"
COUNT_QUERY = "MATCH (n:Episodic) RETURN count(n) AS episodes"


def a_stub_engine(monkeypatch, failing_at=None, row=None) -> dict:
    """An engine that answers one row as the test says, or fails where the test says; what it was asked, and whether it was closed, is recorded."""
    asked = {"queries": [], "closed": False}

    class Stub:
        def execute(self, query):
            asked["queries"].append(query)
            if failing_at == "count":
                raise RuntimeError(ENGINE_TEXT)
            return iter([{"episodes": 0} if row is None else row])

        def close(self):
            asked["closed"] = True
            if failing_at == "close":
                raise RuntimeError(ENGINE_TEXT)

    def connect(*args, **kwargs):
        if failing_at == "open":
            raise RuntimeError(ENGINE_TEXT)
        return Stub()

    monkeypatch.setattr(verify_module.relate, "connect", connect)
    return asked


@pytest.mark.parametrize("where", ["open", "count", "close"])
def test_an_engine_error_at_the_open_the_count_or_the_close_refuses_by_class_alone(
    tmp_path, monkeypatch, capsys, where
):
    """The first test of the area (P10) is the open: `RuntimeError` is no `OperationalError`. Before Task 11 only the open was guarded, and a failure at the count left the connection open."""
    settings = real_sources(tmp_path)
    a_stub_engine(monkeypatch, failing_at=where)

    with pytest.raises(BackupError) as raised:
        make_backup(settings, destination(tmp_path))

    assert raised.value.code == "BACKUP_VERIFY_FAILED"
    assert raised.value.began is True
    assert "RuntimeError" in raised.value.message
    assert "engine broke" not in raised.value.message
    assert not destination(tmp_path).exists()
    assert not destination(tmp_path).with_name("backup.partial").exists()

    assert backed_up(monkeypatch, tmp_path, settings, destination(tmp_path)) == 1

    err = capsys.readouterr().err
    assert "moy-backup: " in err and "RuntimeError" in err
    assert "engine broke" not in err


def test_a_count_that_fails_after_a_good_connect_closes_the_connection(
    tmp_path, monkeypatch
):
    settings = real_sources(tmp_path)
    asked = a_stub_engine(monkeypatch, failing_at="count")

    with pytest.raises(BackupError):
        make_backup(settings, destination(tmp_path))

    assert asked["closed"] is True


def test_the_count_is_asked_for_by_a_name_the_query_chooses_and_read_by_it(
    tmp_path, monkeypatch
):
    settings = real_sources(tmp_path)
    asked = a_stub_engine(monkeypatch)

    make_backup(settings, destination(tmp_path))

    assert asked["queries"] == [COUNT_QUERY]
    assert manifest_of(destination(tmp_path))["episodes"] == 0


def test_a_row_without_the_count_is_refused_as_a_count_not_answered(
    tmp_path, monkeypatch
):
    """P13: `count(n)` was a name the engine picked for the query, and a row without it was a traceback."""
    settings = real_sources(tmp_path)
    a_stub_engine(monkeypatch, row={"count(n)": 0})

    with pytest.raises(BackupError) as raised:
        make_backup(settings, destination(tmp_path))

    assert raised.value.code == "BACKUP_VERIFY_FAILED"
    assert "count" in raised.value.message
    assert not destination(tmp_path).with_name("backup.partial").exists()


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
    assert not drawn_check_directories(made)

    captured = capsys.readouterr()
    assert captured.out == (f"Backup made: 2 files, 3 episodes, 0.0 MiB in {made}\n")
    assert "Warning" not in captured.err

    connection = relate.connect(str(made / "graph.rl"), read_only=True)
    try:
        counted = list(connection.execute("MATCH (n:Episodic) RETURN count(n)"))
    finally:
        connection.close()
    assert counted == [{"count(n)": 3}]


def test_the_token_and_the_cloud_key_are_in_neither_the_copy_nor_the_manifest(
    tmp_path, monkeypatch
):
    settings = real_sources(tmp_path)
    (settings.data_dir / "api-token").write_bytes(b"a token is never in a backup")
    (settings.data_dir / "cloud-llm-key").write_bytes(
        b"a key is money, and is not in a backup"
    )

    assert backed_up(monkeypatch, tmp_path, settings, destination(tmp_path)) == 0

    made = destination(tmp_path)
    assert [entry["path"] for entry in manifest_of(made)["files"]] == [
        "graph.rl",
        "ingest.db",
    ]
    assert not (made / "api-token").exists()
    assert not (made / "cloud-llm-key").exists()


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
        if any(part.startswith(".check-") for part in Path(target).parts):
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


def drawn_check_directories(made: Path) -> list[str]:
    """Every entry of a made backup whose name is the journal check's to draw (`.check-` and what `tempfile.mkdtemp` adds); there must be none."""
    return [
        str(entry.relative_to(made))
        for entry in made.rglob("*")
        if entry.name.startswith(".check-")
    ]


def test_an_entry_named_check_at_the_top_of_the_data_directory_is_backed_up(
    tmp_path, monkeypatch
):
    """The first test of the area (P3): a file, then a directory, under the name the journal pass used to make for itself inside the copy."""
    settings = real_sources(tmp_path)
    (settings.data_dir / ".check").write_bytes(b"mine, not the run's")

    assert backed_up(monkeypatch, tmp_path, settings, destination(tmp_path)) == 0

    made = destination(tmp_path)
    assert ".check" in [entry["path"] for entry in manifest_of(made)["files"]]
    assert (made / ".check").read_bytes() == b"mine, not the run's"

    (settings.data_dir / ".check").unlink()
    (settings.data_dir / ".check").mkdir()
    (settings.data_dir / ".check" / "note.txt").write_bytes(b"mine too")
    second = tmp_path / "second-backup"

    assert backed_up(monkeypatch, tmp_path, settings, second) == 0

    assert ".check/note.txt" in [
        entry["path"] for entry in manifest_of(second)["files"]
    ]


def test_the_journal_check_runs_in_a_drawn_private_directory_and_leaves_no_entry(
    tmp_path, monkeypatch
):
    settings = real_sources(tmp_path)
    real_connect = sqlite3.connect
    drawn: list[tuple[str, int]] = []

    def connect(database, *args, **kwargs):
        directory = Path(database).parent
        drawn.append((directory.name, stat.S_IMODE(directory.stat().st_mode)))
        return real_connect(database, *args, **kwargs)

    monkeypatch.setattr(verify_module.sqlite3, "connect", connect)

    assert backed_up(monkeypatch, tmp_path, settings, destination(tmp_path)) == 0

    [(name, mode)] = drawn
    assert name.startswith(".check-") and len(name) > len(".check-")
    assert mode == 0o700
    assert not drawn_check_directories(destination(tmp_path))


def test_the_contract_names_the_prefix_of_the_check_directory_and_no_fixed_name():
    """`CHECK_DIRECTORY` left with Task 12: what stays is the prefix."""
    assert manifest_module.CHECK_PREFIX == ".check-"
    assert not hasattr(manifest_module, "CHECK_DIRECTORY")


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


def two_journals(tmp_path, monkeypatch) -> IngestSettings:
    """A data directory holding `ingest.db` and `ingest-sample.db`, each a journal `open_journal` made, and a real graph of three episodes."""
    from tests.memory_of_you.fakes.source import SAMPLE
    from tests.memory_of_you.ingest.test_sources import made_by

    settings = real_sources(tmp_path, with_journal=False)
    made_by("telegram", settings)
    made_by(SAMPLE.id, settings)
    return settings


def test_a_backup_of_two_journals_passes_each_and_lists_both(
    tmp_path, monkeypatch, capsys
):
    """The first test of the area (Task 9): since Task 5 a data directory can hold `ingest-<source id>.db` beside `ingest.db`, and such a journal would travel unchecked and unnamed."""
    settings = two_journals(tmp_path, monkeypatch)

    assert backed_up(monkeypatch, tmp_path, settings, destination(tmp_path)) == 0

    made = destination(tmp_path)
    manifest = manifest_of(made)
    assert manifest["journal"] == "ingest.db"
    assert manifest["journals"] == ["ingest-sample.db"]
    for name in ("ingest.db", "ingest-sample.db"):
        connection = sqlite3.connect(made / name)
        try:
            assert list(connection.execute("PRAGMA integrity_check")) == [("ok",)]
        finally:
            connection.close()
    assert not drawn_check_directories(made)


def test_another_journal_whose_copy_fails_the_check_is_exit_1_and_names_its_file(
    tmp_path, monkeypatch, capsys
):
    """A journal of the listing, other than the configured one, fails the run as the first does: exit 1, nothing left behind, and the same sentence with its file named."""
    settings = two_journals(tmp_path, monkeypatch)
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

    assert backed_up(monkeypatch, tmp_path, settings, destination(tmp_path)) == 1

    err = capsys.readouterr().err
    assert "ingest-sample.db" in err
    assert "integrity check" in err
    assert not destination(tmp_path).exists()


def test_a_second_journal_runs_in_a_drawn_private_directory_of_its_own(
    tmp_path, monkeypatch
):
    """Each journal gets `journal_pass` in a drawn private directory of its own: two journals, two directories, both gone after."""
    settings = two_journals(tmp_path, monkeypatch)
    real_connect = sqlite3.connect
    drawn: list[str] = []

    def connect(database, *args, **kwargs):
        directory = Path(database).parent
        drawn.append(directory.name)
        assert stat.S_IMODE(directory.stat().st_mode) == 0o700
        return real_connect(database, *args, **kwargs)

    monkeypatch.setattr(verify_module.sqlite3, "connect", connect)

    assert backed_up(monkeypatch, tmp_path, settings, destination(tmp_path)) == 0

    assert len(drawn) == 2
    assert len(set(drawn)) == 2
    assert all(name.startswith(".check-") for name in drawn)
    assert not drawn_check_directories(destination(tmp_path))
