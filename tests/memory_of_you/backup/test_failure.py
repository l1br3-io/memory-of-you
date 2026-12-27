"""However a run fails, it leaves nothing behind and the envelope says what happened: an interrupt, an error no table has a row for, a file that cannot be read or written. The exit code follows the run's state, not the error's code. Every test works on directories it made itself."""

import errno
import io
import os
from pathlib import Path

import pytest

from memory_of_you.backup import copy as copy_module
from memory_of_you.backup import verify as verify_module
from memory_of_you.backup.cli import backup
from memory_of_you.backup.copy import make_backup
from tests.memory_of_you.backup.test_copy import (
    SENTINEL,
    at_the_command_line,
    destination,
    fake_writer,
    partial_of,
    refused,
    sources,
    stub_engine,
)


def exit_code_of(command) -> int:
    """The command's exit code, or a failure that says an exception escaped it: an interrupt that escapes a test ends the whole pytest run."""
    try:
        return command()
    except BaseException as escaped:  # noqa: BLE001
        pytest.fail(f"the command let {type(escaped).__name__} escape", pytrace=False)


def test_an_interrupt_inside_the_run_leaves_nothing_behind_and_exits_1(
    tmp_path, monkeypatch, capsys
):
    """The first test of the area (P12): Ctrl-C lands while the files are copied."""
    settings = sources(tmp_path)

    def interrupt(source, target):
        raise KeyboardInterrupt

    monkeypatch.setattr(copy_module, "_copy_file", interrupt)
    at_the_command_line(monkeypatch, settings)

    assert exit_code_of(lambda: backup([str(destination(tmp_path))])) == 1

    err = capsys.readouterr().err
    assert err.startswith("moy-backup: ")
    assert "Interrupted" in err and "nothing is left behind" in err
    assert SENTINEL not in err
    assert not partial_of(destination(tmp_path)).exists()
    assert not destination(tmp_path).exists()


def test_an_interrupt_before_anything_is_made_exits_2(tmp_path, monkeypatch, capsys):
    settings = sources(tmp_path)

    def interrupt(settings_):
        raise KeyboardInterrupt

    monkeypatch.setattr(copy_module, "list_sources", interrupt)
    at_the_command_line(monkeypatch, settings)

    assert exit_code_of(lambda: backup([str(destination(tmp_path))])) == 2

    err = capsys.readouterr().err
    assert err.startswith("moy-backup: ")
    assert "Interrupted" in err
    assert [entry.name for entry in tmp_path.iterdir()] == ["data"]


def test_an_unexpected_error_inside_the_run_is_named_by_its_class_alone(
    tmp_path, monkeypatch, capsys
):
    settings = sources(tmp_path)

    def broken(*args, **kwargs):
        raise RuntimeError(f"the engine broke on {SENTINEL}")

    monkeypatch.setattr(copy_module, "engine_pass", broken)
    at_the_command_line(monkeypatch, settings)

    assert exit_code_of(lambda: backup([str(destination(tmp_path))])) == 1

    err = capsys.readouterr().err
    assert "RuntimeError" in err
    assert "the engine broke" not in err
    assert SENTINEL not in err
    assert not partial_of(destination(tmp_path)).exists()


@pytest.mark.parametrize("step", ["listing", "space count"])
def test_a_listing_or_space_count_that_raises_anything_else_exits_2_by_class_alone(
    tmp_path, monkeypatch, capsys, step
):
    settings = sources(tmp_path)

    def broken(*args, **kwargs):
        raise ValueError(f"broken on {SENTINEL}")

    if step == "listing":
        monkeypatch.setattr(copy_module, "list_sources", broken)
    else:
        monkeypatch.setattr(copy_module.shutil, "disk_usage", broken)
    at_the_command_line(monkeypatch, settings)

    assert exit_code_of(lambda: backup([str(destination(tmp_path))])) == 2

    err = capsys.readouterr().err
    assert "moy-backup: " in err and "ValueError" in err
    assert "broken on" not in err
    assert SENTINEL not in err
    assert not destination(tmp_path).exists()


def test_a_subdirectory_that_cannot_be_read_is_refused_by_name_and_reason(
    tmp_path, monkeypatch, capsys
):
    """P4: before anything is written, the envelope names the directory by relative path with the system's reason."""
    settings = sources(tmp_path)
    locked = settings.data_dir / "locked"
    locked.mkdir()
    real_iterdir = Path.iterdir

    def refusing(self):
        if self == locked:
            raise PermissionError(errno.EACCES, "Permission denied", str(self))
        return real_iterdir(self)

    monkeypatch.setattr(Path, "iterdir", refusing)
    at_the_command_line(monkeypatch, settings)

    assert exit_code_of(lambda: backup([str(destination(tmp_path))])) == 2

    err = capsys.readouterr().err
    assert "moy-backup: locked could not be read: Permission denied" in err
    assert str(settings.data_dir) not in err
    assert [entry.name for entry in tmp_path.iterdir()] == ["data"]


@pytest.mark.parametrize(
    "change, hint_of_the_pre_flight",
    [("symlink", "Remove or replace"), ("vanished graph", "Start `just serve` once")],
)
def test_a_rule_of_the_pre_flight_that_trips_mid_run_is_changed_with_the_stability_hint(
    tmp_path, monkeypatch, capsys, change, hint_of_the_pre_flight
):
    """P1a: a symlink appears in the data directory during the copy. P1b: the graph file vanishes then."""
    settings = sources(tmp_path)

    def arrive(data):
        os.symlink("graph.rl", data / "arrived-link")

    def vanish(data):
        (data / "graph.rl").unlink()

    monkeypatch.setattr(
        copy_module,
        "list_sources",
        fake_writer(arrive if change == "symlink" else vanish),
    )
    at_the_command_line(monkeypatch, settings)

    assert exit_code_of(lambda: backup([str(destination(tmp_path))])) == 1

    err = capsys.readouterr().err
    assert "changed while it was copied" in err
    assert "just serve" in err and "just ingest" in err
    assert hint_of_the_pre_flight not in err
    assert not partial_of(destination(tmp_path)).exists()
    assert not destination(tmp_path).exists()


def test_a_partial_directory_that_cannot_be_made_is_a_destination_that_exits_2(
    tmp_path, monkeypatch, capsys
):
    """P2: the destination's parent cannot take the partial directory."""
    settings = sources(tmp_path)
    real_mkdir = Path.mkdir

    def refusing(self, *args, **kwargs):
        if self.name.endswith(".partial"):
            raise PermissionError(errno.EACCES, "Permission denied", str(self))
        return real_mkdir(self, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", refusing)
    at_the_command_line(monkeypatch, settings)

    assert exit_code_of(lambda: backup([str(destination(tmp_path))])) == 2

    err = capsys.readouterr().err
    assert "moy-backup: " in err and "could not be made: Permission denied" in err
    assert "by hand" not in err
    assert [entry.name for entry in tmp_path.iterdir()] == ["data"]


def test_a_source_that_cannot_be_read_is_named_by_its_relative_path_and_reason(
    tmp_path, monkeypatch, capsys
):
    """P5: the sentinel is in the unreadable file, and in no line of the envelope."""
    settings = sources(tmp_path)
    unreadable = settings.data_dir / "graph.rl"
    real_open = io.open

    def refusing(file, mode="r", *args, **kwargs):
        if isinstance(file, (str, Path)) and "r" in mode and Path(file) == unreadable:
            raise PermissionError(errno.EACCES, "Permission denied", str(file))
        return real_open(file, mode, *args, **kwargs)

    monkeypatch.setattr(io, "open", refusing)
    at_the_command_line(monkeypatch, settings)

    assert exit_code_of(lambda: backup([str(destination(tmp_path))])) == 1

    err = capsys.readouterr().err
    assert "moy-backup: graph.rl could not be read: Permission denied" in err
    assert SENTINEL not in err
    assert not partial_of(destination(tmp_path)).exists()


def test_a_disk_that_fills_in_the_journal_pass_names_the_file_and_says_to_free_space(
    tmp_path, monkeypatch, capsys
):
    """P6b: a write that runs out of space names no file, so the pass names the one it writes."""
    settings = sources(tmp_path)
    stub_engine(monkeypatch)

    def full(source, target):
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))

    monkeypatch.setattr(verify_module.shutil, "copyfile", full)
    at_the_command_line(monkeypatch, settings)

    assert exit_code_of(lambda: backup([str(destination(tmp_path))])) == 1

    err = capsys.readouterr().err
    assert "moy-backup: ingest.db could not be written" in err
    assert "No space left on device" in err
    assert "Free space" in err
    assert SENTINEL not in err
    assert not partial_of(destination(tmp_path)).exists()


@pytest.mark.parametrize(
    "number, reason",
    [(errno.EIO, "Input/output error"), (None, "a reason the system did not name")],
)
def test_a_failure_that_names_no_path_says_what_the_run_was_doing(
    tmp_path, monkeypatch, number, reason
):
    settings = sources(tmp_path)

    def failing(descriptor):
        raise OSError(number, os.strerror(number)) if number else OSError()

    monkeypatch.setattr(copy_module.os, "fsync", failing)

    error = refused(settings, destination(tmp_path))

    assert error.code == "BACKUP_IO"
    assert error.began is True
    assert (
        error.message == f"The backup could not go on while copying the files: {reason}"
    )
    assert "Run the backup again" in error.hint
    assert "Free space" not in error.hint
    assert not partial_of(destination(tmp_path)).exists()


@pytest.mark.parametrize("leaving", [SystemExit(3), GeneratorExit()])
def test_system_exit_and_generator_exit_are_raised_again_after_the_removal(
    tmp_path, monkeypatch, leaving
):
    settings = sources(tmp_path)

    def leave(source, target):
        raise leaving

    monkeypatch.setattr(copy_module, "_copy_file", leave)

    with pytest.raises(type(leaving)) as raised:
        make_backup(settings, destination(tmp_path))

    assert raised.value is leaving
    assert not partial_of(destination(tmp_path)).exists()
