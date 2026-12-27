"""The refusals of a backup: what must not be backed up is refused before anything is read, and a refusal leaves nothing behind. Every test works on directories it made itself."""

import builtins
import os
import socket
from collections import namedtuple
from pathlib import Path

import pytest

from memory_of_you.backup.cli import backup
from memory_of_you.backup.copy import (
    SPACE_MARGIN_BYTES,
    BackupError,
    SourceFile,
    list_sources,
    make_backup,
)
from memory_of_you.ingest import IngestSettings


def sources(tmp_path: Path, **overrides) -> IngestSettings:
    """A data directory a backup would accept, at `tmp_path/data`: the destination the tests aim at stays beside it, never inside it."""
    data = tmp_path / "data"
    data.mkdir(parents=True, exist_ok=True)
    (data / "graph.rl").write_bytes(b"store bytes")
    (data / "ingest.db").write_bytes(b"journal bytes")
    return IngestSettings(data_dir=data, **overrides)


def destination(tmp_path: Path) -> Path:
    """The destination the tests aim at: beside the data directory, never inside it."""
    return tmp_path / "backup"


def refused(settings: IngestSettings, destination: Path) -> BackupError:
    """The refusal `make_backup` raises for this arrangement."""
    with pytest.raises(BackupError) as caught:
        make_backup(settings, destination)
    return caught.value


def test_a_symlink_under_the_data_directory_is_refused_before_any_file_is_read(
    tmp_path, monkeypatch, capsys
):
    settings = sources(tmp_path)
    (settings.data_dir / "sub").mkdir()
    os.symlink("graph.rl", settings.data_dir / "sub" / "link")

    opened: list[str] = []
    real_open = builtins.open

    def recording(file, *args, **kwargs):
        opened.append(str(file))
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", recording)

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
    settings = sources(data, journal_path=outside_journal)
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


def test_space_below_the_listing_plus_the_margin_is_refused_with_both_numbers(
    tmp_path, monkeypatch
):
    settings = sources(tmp_path)
    listing = list_sources(settings)
    required = sum(entry.bytes for entry in listing) + SPACE_MARGIN_BYTES

    usage = namedtuple("usage", "total used free")

    def fake_disk_usage(path):
        return usage(total=10**9, used=0, free=required - 1)

    monkeypatch.setattr("memory_of_you.backup.copy.shutil.disk_usage", fake_disk_usage)

    error = refused(settings, destination(tmp_path))

    assert error.code == "BACKUP_NO_SPACE"
    # Both numbers travel in the refusal's message; the envelope that prints it
    # on stderr is the command line's, proven in test_cli.py.
    assert str(required) in error.message
    assert str(required - 1) in error.message
    assert not destination(tmp_path).exists()


def test_api_token_at_the_top_is_not_in_the_listing(tmp_path):
    settings = sources(tmp_path)
    (settings.data_dir / "api-token").write_bytes(b"a token is never in a backup")

    listing = list_sources(settings)

    assert [entry.path for entry in listing] == ["graph.rl", "ingest.db"]


def test_the_listing_holds_every_regular_file_by_relative_path_sorted(tmp_path):
    settings = sources(tmp_path)
    (settings.data_dir / "sub").mkdir()
    (settings.data_dir / "sub" / "deep.txt").write_bytes(b"deep")

    listing = list_sources(settings)

    assert listing == [
        SourceFile("graph.rl", len(b"store bytes")),
        SourceFile("ingest.db", len(b"journal bytes")),
        SourceFile("sub/deep.txt", len(b"deep")),
    ]
