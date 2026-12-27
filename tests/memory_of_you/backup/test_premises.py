"""The five premises of the backup module, proven on the real engine: a copy of a store opens read-only, changes nothing, a broken copy is refused, nothing sits beside a store, and a WAL journal travels with its -wal file. No model is called, and no test skips."""

import hashlib
import shutil
import sqlite3
from pathlib import Path

import pytest
import relate

# The store name follows the graph's own: a `.rl` path, which the engine keeps
# as one file (the WAL, the snapshot and the catalog inside it).
STORE = "store.rl"
EPISODES = ("one", "two", "three")


def make_store(directory: Path) -> Path:
    """A store with three Episodic nodes, made the way the engine's own API does
    it, and closed, so everything it holds is folded into the one file."""
    path = directory / STORE
    connection = relate.connect(str(path))
    try:
        for uuid in EPISODES:
            connection.execute(
                f"CREATE (n:Episodic {{uuid: '{uuid}', content: 'body {uuid}'}})"
            )
        connection.commit()
    finally:
        connection.close()
    return path


def byte_copy(source: Path, directory: Path) -> Path:
    """The copy the backup module will one day make: the bytes, read once."""
    directory.mkdir(parents=True, exist_ok=True)
    copy = directory / source.name
    shutil.copyfile(source, copy)
    return copy


def digest_listing(directory: Path) -> dict[str, str]:
    """Every file's name with the first bytes of its digest, so the test sees a
    file added, changed or removed, and can name it when it fails."""
    return {
        entry.name: hashlib.sha256(entry.read_bytes()).hexdigest()[:12]
        for entry in sorted(directory.iterdir())
    }


def test_a_byte_copy_of_a_closed_store_opens_read_only_and_counts_its_episodes(
    tmp_path,
):
    make_store(tmp_path)
    # The premise starts here: a closed store is one file, so the copy is too.
    assert digest_listing(tmp_path) == {STORE: digest_listing(tmp_path)[STORE]}
    assert len(list(tmp_path.iterdir())) == 1

    copy = byte_copy(tmp_path / STORE, tmp_path / "copy")
    connection = relate.connect(str(copy), read_only=True)
    try:
        counted = list(connection.execute("MATCH (n:Episodic) RETURN count(n)"))
    finally:
        connection.close()

    assert counted == [{"count(n)": len(EPISODES)}]


def test_a_read_only_open_adds_changes_and_removes_nothing_under_the_copy(tmp_path):
    make_store(tmp_path)
    copy = byte_copy(tmp_path / STORE, tmp_path / "copy")
    before = digest_listing(tmp_path / "copy")

    connection = relate.connect(str(copy), read_only=True)
    try:
        list(connection.execute("MATCH (n:Episodic) RETURN count(n)"))
    finally:
        connection.close()

    after = digest_listing(tmp_path / "copy")
    # A marker the engine added would be a new name here, recorded by the diff.
    assert before == after, f"the read-only open changed the copy: {before} -> {after}"


def test_a_read_only_open_of_a_truncated_copy_raises_operational_error(tmp_path):
    make_store(tmp_path)
    copy = byte_copy(tmp_path / STORE, tmp_path / "copy")
    whole = copy.read_bytes()
    copy.write_bytes(whole[: len(whole) // 2])

    with pytest.raises(relate.OperationalError):
        relate.connect(str(copy), read_only=True)


def test_a_closed_store_leaves_no_file_beside_it(tmp_path):
    make_store(tmp_path)

    assert [entry.name for entry in sorted(tmp_path.iterdir())] == [STORE]


def test_a_store_while_a_connection_holds_it_open_leaves_no_file_beside_it(tmp_path):
    path = tmp_path / STORE
    connection = relate.connect(str(path))
    try:
        connection.execute("CREATE (n:Episodic {uuid: 'held', content: 'body held'})")
        connection.commit()
        # The moment the copy pass would meet: the store, written, held open.
        assert [entry.name for entry in sorted(tmp_path.iterdir())] == [STORE]
    finally:
        connection.close()
    assert [entry.name for entry in sorted(tmp_path.iterdir())] == [STORE]


def test_a_wal_journals_committed_row_reads_back_from_a_copy_of_both_files(tmp_path):
    journal = tmp_path / "journal.sqlite3"
    writer = sqlite3.connect(journal, timeout=1)
    writer.execute("PRAGMA journal_mode = WAL")
    writer.execute("CREATE TABLE progress (chat_id TEXT PRIMARY KEY, last_id INTEGER)")
    writer.execute("INSERT INTO progress VALUES ('c1', 42)")
    writer.commit()
    # A second connection holds the database open, so the last-close fold never
    # runs while the copy is taken and the committed row stays in the -wal file.
    holder = sqlite3.connect(journal, timeout=1)
    holder.execute("SELECT 1").fetchone()
    wal = tmp_path / "journal.sqlite3-wal"
    assert wal.stat().st_size > 0, "the committed row must still sit in the -wal file"

    copy_dir = tmp_path / "copy"
    copy_dir.mkdir()
    shutil.copyfile(journal, copy_dir / journal.name)
    shutil.copyfile(wal, copy_dir / wal.name)
    writer.close()
    holder.close()

    reader = sqlite3.connect(copy_dir / journal.name)
    try:
        row = reader.execute(
            "SELECT last_id FROM progress WHERE chat_id = 'c1'"
        ).fetchone()
        integrity = reader.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        reader.close()

    assert row == (42,)
    assert integrity == "ok"
