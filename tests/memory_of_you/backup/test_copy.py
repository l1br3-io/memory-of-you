"""The refusals and the passes of a backup: what must not be backed up is refused before anything is read; what is copied is read again and read back, and a refusal leaves nothing behind. Every test works on directories it made itself."""

import hashlib
import io
import os
import shutil
import socket
import sqlite3
import stat
from collections import namedtuple
from collections.abc import Callable
from pathlib import Path

import pytest

from memory_of_you.backup import copy as copy_module
from memory_of_you.backup import verify as verify_module
from memory_of_you.backup.cli import backup
from memory_of_you.backup.copy import (
    SPACE_MARGIN_BYTES,
    BackupError,
    SourceFile,
    list_sources,
    make_backup,
)
from memory_of_you.ingest import IngestSettings

# Planted in the fake graph file and in the fake journal row: no line of
# stdout, stderr or the captured log in any test of this area may hold it.
SENTINEL = "sentinel-personal-4b2d"
GRAPH_BYTES = b"store bytes: " + SENTINEL.encode()


def sources(tmp_path: Path, **overrides) -> IngestSettings:
    """A data directory a backup would accept, at `tmp_path/data`: the destination the tests aim at stays beside it, never inside it.

    The graph is a fake file; the journal is a real SQLite database, whose one
    row holds the sentinel.
    """
    data = tmp_path / "data"
    data.mkdir(parents=True, exist_ok=True)
    (data / "graph.rl").write_bytes(GRAPH_BYTES)
    if not (data / "ingest.db").exists():
        journal = sqlite3.connect(data / "ingest.db")
        try:
            journal.execute(
                "CREATE TABLE progress (chat_id TEXT PRIMARY KEY, row TEXT)"
            )
            journal.execute("INSERT INTO progress VALUES ('c1', ?)", (SENTINEL,))
            journal.commit()
        finally:
            journal.close()
    return IngestSettings(data_dir=data, **overrides)


def destination(tmp_path: Path) -> Path:
    """The destination the tests aim at: beside the data directory, never inside it."""
    return tmp_path / "backup"


def refused(settings: IngestSettings, destination: Path) -> BackupError:
    """The refusal `make_backup` raises for this arrangement."""
    with pytest.raises(BackupError) as caught:
        make_backup(settings, destination)
    return caught.value


def at_the_command_line(monkeypatch, settings: IngestSettings) -> None:
    """The environment a command-line run reads: the data directory of this test."""
    monkeypatch.setenv("MOY_DATA_DIR", str(settings.data_dir))


def record_opens(monkeypatch) -> list[str]:
    """Every `open` of the run, by path: `Path.open` holds `io.open` itself, so that is the name patched."""
    opened: list[str] = []
    real_open = io.open

    def recording(file, *args, **kwargs):
        opened.append(str(file))
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(io, "open", recording)
    return opened


def test_a_symlink_under_the_data_directory_is_refused_before_any_file_is_read(
    tmp_path, monkeypatch, capsys
):
    settings = sources(tmp_path)
    (settings.data_dir / "sub").mkdir()
    os.symlink("graph.rl", settings.data_dir / "sub" / "link")
    at_the_command_line(monkeypatch, settings)
    opened = record_opens(monkeypatch)

    assert backup([str(destination(tmp_path))]) == 2

    assert not any(str(settings.data_dir) in path for path in opened), opened
    assert not destination(tmp_path).exists()
    assert "moy-backup:" in capsys.readouterr().err


def test_a_named_pipe_under_the_data_directory_is_refused(tmp_path):
    settings = sources(tmp_path)
    os.mkfifo(settings.data_dir / "pipe")

    error = refused(settings, destination(tmp_path))

    assert error.code == "BACKUP_UNSAFE_ENTRY"
    assert "pipe" in error.message
    assert not destination(tmp_path).exists()


def test_a_socket_under_the_data_directory_is_refused(tmp_path):
    settings = sources(tmp_path)
    door = settings.data_dir / "door.sock"
    holder = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        holder.bind(str(door))
        error = refused(settings, destination(tmp_path))
    finally:
        holder.close()
        door.unlink(missing_ok=True)

    assert error.code == "BACKUP_UNSAFE_ENTRY"


def test_a_data_directory_or_graph_file_that_is_not_there_is_refused(tmp_path):
    absent = refused(
        IngestSettings(data_dir=tmp_path / "nowhere"), destination(tmp_path)
    )
    assert absent.code == "BACKUP_NOTHING_TO_COPY"

    empty = tmp_path / "empty"
    empty.mkdir()
    (empty / "ingest.db").write_bytes(b"journal bytes")
    no_graph = refused(IngestSettings(data_dir=empty), destination(tmp_path))
    assert no_graph.code == "BACKUP_NOTHING_TO_COPY"
    assert "graph.rl" in no_graph.message


def test_a_graph_or_journal_outside_the_data_directory_is_refused(tmp_path):
    data = tmp_path / "data"
    outside = tmp_path / "outside.rl"
    outside.write_bytes(b"store bytes")
    settings = sources(tmp_path, graph_path=outside)
    error = refused(settings, destination(tmp_path))
    assert error.code == "BACKUP_SOURCE_OUTSIDE"

    (data / "graph.rl").unlink()
    outside.unlink()
    outside_journal = tmp_path / "outside.db"
    outside_journal.write_bytes(b"journal bytes")
    settings = sources(tmp_path, journal_path=outside_journal)
    error = refused(settings, destination(tmp_path))
    assert error.code == "BACKUP_SOURCE_OUTSIDE"


def test_a_manifest_json_at_the_top_of_the_data_directory_is_refused(tmp_path):
    settings = sources(tmp_path)
    (settings.data_dir / "manifest.json").write_bytes(b"{}")

    error = refused(settings, destination(tmp_path))

    assert error.code == "BACKUP_UNSAFE_ENTRY"
    assert "manifest.json" in error.message


@pytest.mark.parametrize("form", ["file", "directory", "dangling-link"])
def test_a_destination_that_exists_in_any_form_is_refused_and_untouched(tmp_path, form):
    settings = sources(tmp_path)
    existing = destination(tmp_path)
    if form == "file":
        existing.write_bytes(b"mine")
    elif form == "directory":
        existing.mkdir()
        (existing / "kept.txt").write_bytes(b"mine")
    else:
        os.symlink(tmp_path / "nowhere", existing)

    refused(settings, existing)

    assert os.path.lexists(existing)
    if form == "file":
        assert existing.read_bytes() == b"mine"
    elif form == "directory":
        assert (existing / "kept.txt").read_bytes() == b"mine"


def test_a_destination_whose_parent_is_missing_is_refused(tmp_path):
    settings = sources(tmp_path)

    error = refused(settings, tmp_path / "no-such-parent" / "backup")

    assert error.code == "BACKUP_DESTINATION"


def test_a_destination_that_holds_or_lies_inside_the_data_directory_is_refused(
    tmp_path,
):
    outer = tmp_path / "outer"
    settings = sources(outer)

    # A destination that holds the data directory exists in any form by that
    # very fact, so its refusal is right under either condition of the table.
    holds = refused(settings, outer)
    assert holds.code == "BACKUP_DESTINATION"

    lies_inside = refused(settings, outer / "data" / "backup")
    assert lies_inside.code == "BACKUP_DESTINATION"

    is_the_data_directory = refused(settings, outer / "data")
    assert is_the_data_directory.code == "BACKUP_DESTINATION"


def test_a_git_entry_at_or_above_the_destination_parent_is_refused(tmp_path):
    settings = sources(tmp_path)
    (tmp_path / ".git").mkdir()

    at_the_parent = refused(settings, destination(tmp_path))
    assert at_the_parent.code == "BACKUP_DESTINATION"
    assert ".git" in at_the_parent.message

    (tmp_path / "a" / "b").mkdir(parents=True)
    above = refused(settings, tmp_path / "a" / "b" / "backup")
    assert above.code == "BACKUP_DESTINATION"


def test_a_leftover_partial_directory_is_refused_and_untouched(tmp_path):
    settings = sources(tmp_path)
    partial = destination(tmp_path).with_name("backup.partial")
    partial.mkdir()
    (partial / "kept").write_bytes(b"from an earlier run")

    error = refused(settings, destination(tmp_path))

    assert error.code == "BACKUP_DESTINATION"
    assert (partial / "kept").read_bytes() == b"from an earlier run"


def second_copy_of(listing) -> int:
    """The bytes of the journal, and of the `-wal` and `-shm` siblings that travelled with it."""
    names = {"ingest.db", "ingest.db-wal", "ingest.db-shm"}
    return sum(entry.bytes for entry in listing if entry.path in names)


def hold_a_wal_journal_open(data: Path) -> Callable[[], None]:
    """Put the journal in WAL mode with one committed write, and keep two connections open, so its `-wal` and `-shm` are files of the listing until the returned function is called."""
    path = data / "ingest.db"
    writer = sqlite3.connect(path, timeout=1)
    writer.execute("PRAGMA journal_mode = WAL")
    writer.execute("INSERT INTO progress VALUES ('c2', 43)")
    writer.commit()
    holder = sqlite3.connect(path, timeout=1)
    holder.execute("SELECT 1").fetchone()

    def release() -> None:
        writer.close()
        holder.close()

    return release


def a_free_space_of(monkeypatch, free: dict) -> None:
    """What `shutil.disk_usage` answers wherever it is asked: the count in `free["bytes"]`, which a test may move between two runs."""
    usage = namedtuple("usage", "total used free")

    def disk_usage(path):
        return usage(total=10**9, used=0, free=free["bytes"])

    monkeypatch.setattr(shutil, "disk_usage", disk_usage)


@pytest.mark.parametrize(
    "live_wal", [False, True], ids=["journal", "journal-and-siblings"]
)
def test_space_below_the_listing_the_journal_s_second_copy_and_the_margin_is_refused_with_both_numbers(
    tmp_path, monkeypatch, live_wal
):
    """The first test of the area (P6a): the journal pass copies the journal a second time, and the count did not know it."""
    settings = sources(tmp_path)
    release = hold_a_wal_journal_open(settings.data_dir) if live_wal else lambda: None
    stub_engine(monkeypatch)
    listing = list_sources(settings)
    second = second_copy_of(listing)
    assert second > 0
    assert ("ingest.db-wal" in {entry.path for entry in listing}) is live_wal
    required = sum(entry.bytes for entry in listing) + second + SPACE_MARGIN_BYTES
    free = {"bytes": required - 1}
    a_free_space_of(monkeypatch, free)
    try:
        error = refused(settings, destination(tmp_path))

        assert error.code == "BACKUP_NO_SPACE"
        assert error.began is False
        # Both numbers travel in the refusal's message, and the first is the
        # new count: the listing, with the journal counted twice. The envelope
        # that prints it on stderr is the command line's, proven in test_cli.py.
        assert (
            error.message
            == f"The destination needs {required} bytes free, and {required - 1} are"
        )
        assert not destination(tmp_path).exists()

        # With exactly that much room, the backup is made.
        free["bytes"] = required
        make_backup(settings, destination(tmp_path))
        assert (destination(tmp_path) / "manifest.json").is_file()
    finally:
        release()


def test_a_backup_without_a_journal_asks_for_the_listing_and_the_margin_alone(
    tmp_path, monkeypatch
):
    """As before the amendment: with no journal in the listing there is no second copy to count."""
    settings = sources(tmp_path, journal_path=tmp_path / "data" / "absent.db")
    stub_engine(monkeypatch)
    listing = list_sources(settings)
    required = sum(entry.bytes for entry in listing) + SPACE_MARGIN_BYTES
    free = {"bytes": required - 1}
    a_free_space_of(monkeypatch, free)

    error = refused(settings, destination(tmp_path))

    assert error.code == "BACKUP_NO_SPACE"
    assert (
        error.message
        == f"The destination needs {required} bytes free, and {required - 1} are"
    )

    free["bytes"] = required
    make_backup(settings, destination(tmp_path))
    assert (destination(tmp_path) / "manifest.json").is_file()


def test_api_token_at_the_top_is_not_in_the_listing(tmp_path):
    settings = sources(tmp_path)
    (settings.data_dir / "api-token").write_bytes(b"a token is never in a backup")

    listing = list_sources(settings)

    assert [entry.path for entry in listing] == ["graph.rl", "ingest.db"]


def test_the_cloud_key_at_the_top_is_not_in_the_listing_either(tmp_path):
    settings = sources(tmp_path)
    (settings.data_dir / "api-token").write_bytes(b"a token is never in a backup")
    (settings.data_dir / "cloud-llm-key").write_bytes(
        b"a key is money, and is not in a backup"
    )

    listing = list_sources(settings)

    assert [entry.path for entry in listing] == ["graph.rl", "ingest.db"]


def test_the_listing_holds_every_regular_file_by_relative_path_sorted(tmp_path):
    settings = sources(tmp_path)
    (settings.data_dir / "sub").mkdir()
    (settings.data_dir / "sub" / "deep.txt").write_bytes(b"deep")

    listing = list_sources(settings)

    assert listing == [
        SourceFile("graph.rl", len(GRAPH_BYTES)),
        SourceFile("ingest.db", (settings.data_dir / "ingest.db").stat().st_size),
        SourceFile("sub/deep.txt", len(b"deep")),
    ]


def snapshot(directory: Path) -> dict[str, str]:
    """Every file's name with its digest, so the test sees the directory move."""
    return {
        str(entry.relative_to(directory)): hashlib.sha256(
            entry.read_bytes()
        ).hexdigest()
        for entry in sorted(directory.rglob("*"))
        if entry.is_file()
    }


def fake_writer(mutation):
    """`list_sources` as a writer would meet it: the source moves just before the stability pass takes its listing again."""
    real = copy_module.list_sources
    calls = {"taken": 0}

    def fake(settings):
        calls["taken"] += 1
        if calls["taken"] == 2:
            mutation(settings.data_dir)
        return real(settings)

    return fake


def partial_of(destination: Path) -> Path:
    return destination.with_name(destination.name + ".partial")


def record_durability(monkeypatch) -> dict:
    """What the run did to put its output on disk, in one order: every open through `os.open` with its path and flags, every sync with the path of what was synced, and every rename. A path opened on a directory is among `directories`."""
    real_open, real_fsync, real_rename = os.open, os.fsync, os.rename
    seen = {"opened": [], "events": [], "paths": {}, "directories": set()}

    def opening(path, flags, *args, **kwargs):
        descriptor = real_open(path, flags, *args, **kwargs)
        opened = Path(os.fspath(path))
        seen["paths"][descriptor] = opened
        seen["opened"].append((opened, flags))
        if stat.S_ISDIR(os.fstat(descriptor).st_mode):
            seen["directories"].add(opened)
        return descriptor

    def syncing(descriptor):
        seen["events"].append(("sync", seen["paths"].get(descriptor)))
        return real_fsync(descriptor)

    def renaming(source, target, *args, **kwargs):
        seen["events"].append(("rename", Path(os.fspath(target))))
        return real_rename(source, target, *args, **kwargs)

    monkeypatch.setattr(os, "open", opening)
    monkeypatch.setattr(os, "fsync", syncing)
    monkeypatch.setattr(os, "rename", renaming)
    return seen


def test_a_writer_appending_between_the_passes_is_exit_1_with_the_serve_hint(
    tmp_path, monkeypatch, capsys
):
    settings = sources(tmp_path)

    def append(data):
        with (data / "graph.rl").open("ab") as handle:
            handle.write(b"appended while copied")

    monkeypatch.setattr(copy_module, "list_sources", fake_writer(append))
    at_the_command_line(monkeypatch, settings)

    assert backup([str(destination(tmp_path))]) == 1

    err = capsys.readouterr().err
    assert "moy-backup:" in err
    assert "just serve" in err and "just ingest" in err
    assert SENTINEL not in err
    assert not partial_of(destination(tmp_path)).exists()


def test_a_writer_adding_or_removing_a_file_between_the_listings_refuses(
    tmp_path, monkeypatch
):
    settings = sources(tmp_path)

    def add(data):
        (data / "arrived.midway").write_bytes(b"new")

    monkeypatch.setattr(copy_module, "list_sources", fake_writer(add))
    error = refused(settings, destination(tmp_path))
    assert error.code == "BACKUP_CHANGED"
    assert not partial_of(destination(tmp_path)).exists()

    (tmp_path / "data" / "arrived.midway").unlink()

    def remove(data):
        (data / "ingest.db").unlink()

    monkeypatch.setattr(copy_module, "list_sources", fake_writer(remove))
    error = refused(settings, destination(tmp_path))
    assert error.code == "BACKUP_CHANGED"
    assert not partial_of(destination(tmp_path)).exists()


def stub_engine(monkeypatch) -> None:
    """An engine that counts nothing and closes: the copy-pass tests' graph is plain bytes. The count is read under the name the pass's query chooses (`episodes`)."""

    class Stub:
        def execute(self, query):
            return iter([{"episodes": 0}])

        def close(self):
            pass

    monkeypatch.setattr(verify_module.relate, "connect", lambda *args, **kwargs: Stub())


def test_the_copy_pass_makes_its_private_modes_reads_in_chunks_and_syncs(
    tmp_path, monkeypatch, caplog, capsys
):
    settings = sources(tmp_path)
    monkeypatch.setattr(copy_module, "CHUNK_BYTES", 2)
    stub_engine(monkeypatch)

    reads: list[int] = []
    real_open = io.open
    watched = settings.data_dir / "graph.rl"

    class Recording:
        def __init__(self, handle):
            self._handle = handle

        def read(self, size=-1):
            chunk = self._handle.read(size)
            reads.append(len(chunk))
            return chunk

        def __enter__(self):
            return self

        def __exit__(self, *exception):
            return self._handle.__exit__(*exception)

        def __getattr__(self, name):
            return getattr(self._handle, name)

    def recording(file, mode="r", *args, **kwargs):
        handle = real_open(file, mode, *args, **kwargs)
        # os.fdopen also comes through here, with a descriptor, not a path.
        if "r" in mode and isinstance(file, (str, Path)) and Path(file) == watched:
            return Recording(handle)
        return handle

    # The snapshot goes first, while the recorder is not yet listening: its
    # whole-file reads are not the chunked reads this test is about.
    before = snapshot(settings.data_dir)
    monkeypatch.setattr(io, "open", recording)
    seen = record_durability(monkeypatch)

    make_backup(settings, destination(tmp_path))

    made = destination(tmp_path)
    assert made.is_dir()
    assert stat.S_IMODE(made.stat().st_mode) == 0o700
    assert stat.S_IMODE((made / "graph.rl").stat().st_mode) == 0o600
    assert (made / "graph.rl").read_bytes() == GRAPH_BYTES
    assert (made / "ingest.db").read_bytes() == (
        settings.data_dir / "ingest.db"
    ).read_bytes()
    # The copy pass and the stability pass each read the watched file through,
    # in chunks of two bytes; the last read of each pass through is the empty
    # one at the file's end, and adds nothing to the sum.
    assert reads
    assert all(0 <= taken <= 2 for taken in reads)
    assert sum(reads) == 2 * len(GRAPH_BYTES)
    # Two copied files, and the manifest that Task 4 writes last, are each
    # synced; the partial directory follows them, and the destination's parent
    # follows the rename.
    partial = partial_of(destination(tmp_path))
    assert seen["events"] == [
        ("sync", partial / "graph.rl"),
        ("sync", partial / "ingest.db"),
        ("sync", partial / "manifest.json"),
        ("sync", partial),
        ("rename", made),
        ("sync", tmp_path),
    ]
    assert not partial.exists()
    assert snapshot(settings.data_dir) == before
    assert SENTINEL not in capsys.readouterr().out
    assert SENTINEL not in caplog.text


def test_every_directory_is_synced_deepest_first_then_the_parent_after_the_rename(
    tmp_path, monkeypatch
):
    """The first test of the area (P17): the files were synced and no directory was, so after a power loss the name could be on disk without the entries it needs."""
    settings = sources(tmp_path)
    (settings.data_dir / "sub" / "deep").mkdir(parents=True)
    (settings.data_dir / "sub" / "deep" / "note.txt").write_bytes(b"note")
    (settings.data_dir / "other").mkdir()
    (settings.data_dir / "other" / "x.txt").write_bytes(b"x")
    stub_engine(monkeypatch)
    seen = record_durability(monkeypatch)

    make_backup(settings, destination(tmp_path))

    made = destination(tmp_path)
    partial = partial_of(made)
    assert made.is_dir()
    synced = seen["events"]
    under = [
        path
        for kind, path in synced
        if kind == "sync"
        and path in seen["directories"]
        and (path == partial or path.is_relative_to(partial))
    ]
    # Deepest first, then the partial directory itself.
    assert under == [
        partial / "sub" / "deep",
        partial / "other",
        partial / "sub",
        partial,
    ]
    # All of them before the rename, and the parent after it.
    renamed = synced.index(("rename", made))
    assert synced[:renamed].count(("sync", partial)) == 1
    assert ("sync", tmp_path) not in synced[:renamed]
    assert synced[renamed + 1 :] == [("sync", tmp_path)]
    # A directory is opened as one, where `os.O_DIRECTORY` exists.
    assert [flags for path, flags in seen["opened"] if path == partial] == [
        os.O_RDONLY | os.O_DIRECTORY
    ]

    # Where it does not exist, the directory is opened without it.
    monkeypatch.delattr(os, "O_DIRECTORY")
    make_backup(settings, tmp_path / "again")

    again = tmp_path / "again.partial"
    assert (tmp_path / "again" / "other" / "x.txt").read_bytes() == b"x"
    assert [flags for path, flags in seen["opened"] if path == again] == [os.O_RDONLY]


def test_a_nested_file_lands_with_its_directories_in_the_private_modes(
    tmp_path, monkeypatch
):
    settings = sources(tmp_path)
    (settings.data_dir / "sub" / "deep").mkdir(parents=True)
    (settings.data_dir / "sub" / "deep" / "note.txt").write_bytes(b"note")
    stub_engine(monkeypatch)

    make_backup(settings, destination(tmp_path))

    made = destination(tmp_path)
    assert stat.S_IMODE((made / "sub").stat().st_mode) == 0o700
    assert stat.S_IMODE((made / "sub" / "deep").stat().st_mode) == 0o700
    assert stat.S_IMODE((made / "sub" / "deep" / "note.txt").stat().st_mode) == 0o600


def test_a_copied_file_that_no_longer_holds_the_bytes_is_refused(
    tmp_path, monkeypatch, capsys
):
    settings = sources(tmp_path)
    stub_engine(monkeypatch)
    real_file_digest = hashlib.file_digest
    reads = {"taken": 0}

    class WrongDigest:
        # file_digest hands back a hash object; this one hands back the wrong hex.
        def hexdigest(self):
            return "0" * 64

    def fake_file_digest(handle, algorithm):
        reads["taken"] += 1
        # The read-back hashes every file again; the first one comes back wrong,
        # as it would after a write that dropped a chunk.
        if reads["taken"] == 1:
            return WrongDigest()
        return real_file_digest(handle, algorithm)

    monkeypatch.setattr(
        copy_module.hashlib, "file_digest", fake_file_digest, raising=True
    )
    at_the_command_line(monkeypatch, settings)

    assert backup([str(destination(tmp_path))]) == 1

    err = capsys.readouterr().err
    assert "A copied file no longer holds the bytes that were copied" in err
    assert SENTINEL not in err
    assert not partial_of(destination(tmp_path)).exists()


def test_the_source_is_never_written_even_when_the_copy_refuses(tmp_path, monkeypatch):
    settings = sources(tmp_path)
    real = copy_module.list_sources
    state = {"calls": 0, "after_writer": None}

    def writer(settings_):
        state["calls"] += 1
        if state["calls"] == 2:
            with (settings_.data_dir / "graph.rl").open("ab") as handle:
                handle.write(b"appended while copied")
            listing = real(settings_)
            # The writer's own append is the race; this is what the directory
            # looked like when the run went on from it.
            state["after_writer"] = snapshot(settings_.data_dir)
            return listing
        return real(settings_)

    monkeypatch.setattr(copy_module, "list_sources", writer)

    error = refused(settings, destination(tmp_path))

    assert error.code == "BACKUP_CHANGED"
    assert state["after_writer"] is not None
    assert snapshot(settings.data_dir) == state["after_writer"]


def test_a_partial_that_cannot_be_removed_prints_its_path_and_stays(
    tmp_path, monkeypatch, capsys
):
    settings = sources(tmp_path)

    def append(data):
        with (data / "graph.rl").open("ab") as handle:
            handle.write(b"appended while copied")

    def refuse_removal(path, *args, **kwargs):
        raise OSError("disk insists")

    monkeypatch.setattr(copy_module, "list_sources", fake_writer(append))
    monkeypatch.setattr(copy_module.shutil, "rmtree", refuse_removal)
    at_the_command_line(monkeypatch, settings)

    assert backup([str(destination(tmp_path))]) == 1

    err = capsys.readouterr().err
    assert str(partial_of(destination(tmp_path))) in err
    assert SENTINEL not in err
    # What could not be removed is left where it was, for the owner's hand.
    assert partial_of(destination(tmp_path)).exists()
