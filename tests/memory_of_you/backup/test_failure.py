"""However a run fails, it leaves nothing behind and the envelope says what happened: an interrupt, an error no table has a row for, a file that cannot be read or written. The exit code follows the run's state, not the error's code. Every test works on directories it made itself."""

import errno
import io
import os
import stat
from pathlib import Path

import pytest

from memory_of_you.backup import copy as copy_module
from memory_of_you.backup import restore as restore_module
from memory_of_you.backup import verify as verify_module
from memory_of_you.backup.cli import backup, restore
from memory_of_you.backup.copy import make_backup
from memory_of_you.backup.manifest import BackupError
from memory_of_you.backup.restore import restore_backup
from memory_of_you.ingest import IngestSettings
from tests.memory_of_you.backup.test_copy import (
    SENTINEL,
    at_the_command_line,
    destination,
    fake_writer,
    partial_of,
    record_durability,
    refused,
    sources,
    stub_engine,
)
from tests.memory_of_you.backup.test_manifest import a_backup
from tests.memory_of_you.backup.test_restore import a_nested_backup, into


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


# The restore's safety net: the same rules, on the other command.


def a_restorable_backup(tmp_path, monkeypatch) -> Path:
    """A backup the restore takes all the way: one file, no journal, and an engine that counts nothing."""
    monkeypatch.setenv("MOY_DATA_DIR", str(tmp_path / "data"))
    stub_engine(monkeypatch)
    return a_backup(tmp_path, episodes=0)[0]


def test_an_interrupt_inside_a_restore_leaves_nothing_behind_and_exits_1(
    tmp_path, monkeypatch, capsys
):
    """The first test of the area: Ctrl-C lands while the files are written."""
    backup_dir = a_restorable_backup(tmp_path, monkeypatch)

    def interrupt(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(restore_module, "_write_pass", interrupt)

    assert exit_code_of(lambda: restore([str(backup_dir), str(into(tmp_path))])) == 1

    err = capsys.readouterr().err
    assert err.startswith("moy-restore: ")
    assert "Interrupted" in err and "nothing is left behind" in err
    assert not into(tmp_path).exists()
    assert not into(tmp_path).with_name("into.partial").exists()


def test_an_interrupt_before_anything_is_written_exits_2(tmp_path, monkeypatch, capsys):
    backup_dir = a_restorable_backup(tmp_path, monkeypatch)

    def interrupt(backup_dir_):
        raise KeyboardInterrupt

    monkeypatch.setattr(restore_module, "read_manifest", interrupt)

    assert exit_code_of(lambda: restore([str(backup_dir), str(into(tmp_path))])) == 2

    err = capsys.readouterr().err
    assert err.startswith("moy-restore: ") and "Interrupted" in err
    assert not into(tmp_path).exists()


def test_an_unexpected_error_inside_a_restore_is_named_by_its_class_alone(
    tmp_path, monkeypatch, capsys
):
    backup_dir = a_restorable_backup(tmp_path, monkeypatch)

    def broken(*args, **kwargs):
        raise RuntimeError(f"the engine broke on {SENTINEL}")

    monkeypatch.setattr(restore_module, "engine_pass", broken)

    assert exit_code_of(lambda: restore([str(backup_dir), str(into(tmp_path))])) == 1

    err = capsys.readouterr().err
    assert "RuntimeError" in err
    assert "the engine broke" not in err
    assert SENTINEL not in err
    assert not into(tmp_path).exists()
    assert not into(tmp_path).with_name("into.partial").exists()


@pytest.mark.parametrize(
    "trouble, reason",
    [
        ("cannot be read", "Permission denied"),
        ("vanishes between the checks", "No such file or directory"),
    ],
)
def test_a_file_of_the_backup_that_cannot_be_read_or_vanishes_writes_nothing(
    tmp_path, monkeypatch, capsys, trouble, reason
):
    backup_dir = a_restorable_backup(tmp_path, monkeypatch)
    file = backup_dir / "graph.rl"
    if trouble == "cannot be read":
        real_open = io.open

        def refusing(source, mode="r", *args, **kwargs):
            if isinstance(source, (str, Path)) and "r" in mode and Path(source) == file:
                raise PermissionError(errno.EACCES, "Permission denied", str(source))
            return real_open(source, mode, *args, **kwargs)

        monkeypatch.setattr(io, "open", refusing)
    else:
        real_stat = Path.stat
        checks = {"taken": 0}

        def vanishing(self, *args, **kwargs):
            seen = real_stat(self, *args, **kwargs)
            # `is_file` looks first (`lstat` comes through here too, then the
            # stat that reads the size); the file goes after that second look,
            # before the open that reads it.
            if self == file and kwargs.get("follow_symlinks", True):
                checks["taken"] += 1
                if checks["taken"] == 2:
                    self.unlink()
            return seen

        monkeypatch.setattr(Path, "stat", vanishing)

    assert exit_code_of(lambda: restore([str(backup_dir), str(into(tmp_path))])) == 2

    err = capsys.readouterr().err
    assert f"moy-restore: graph.rl could not be read: {reason}" in err
    assert str(backup_dir) not in err
    assert not into(tmp_path).exists()
    assert not into(tmp_path).with_name("into.partial").exists()


def test_a_file_of_the_backup_that_cannot_be_read_is_refused_as_a_file(
    tmp_path, monkeypatch
):
    backup_dir = a_restorable_backup(tmp_path, monkeypatch)
    real_open = io.open
    file = backup_dir / "graph.rl"

    def refusing(source, mode="r", *args, **kwargs):
        if isinstance(source, (str, Path)) and "r" in mode and Path(source) == file:
            raise PermissionError(errno.EACCES, "Permission denied", str(source))
        return real_open(source, mode, *args, **kwargs)

    monkeypatch.setattr(io, "open", refusing)

    with pytest.raises(BackupError) as raised:
        restore_backup(IngestSettings(), backup_dir, into(tmp_path))

    assert raised.value.code == "RESTORE_FILE"
    assert raised.value.began is False
    assert raised.value.message == "graph.rl could not be read: Permission denied"


def test_a_destination_whose_parent_cannot_take_the_partial_is_exit_2(
    tmp_path, monkeypatch, capsys
):
    backup_dir = a_restorable_backup(tmp_path, monkeypatch)
    real_mkdir = Path.mkdir

    def refusing(self, *args, **kwargs):
        if self.name.endswith(".partial"):
            raise PermissionError(errno.EACCES, "Permission denied", str(self))
        return real_mkdir(self, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", refusing)

    assert exit_code_of(lambda: restore([str(backup_dir), str(into(tmp_path))])) == 2

    err = capsys.readouterr().err
    assert "moy-restore: " in err and "could not be made: Permission denied" in err
    assert "by hand" not in err
    assert not into(tmp_path).exists()
    assert not into(tmp_path).with_name("into.partial").exists()


def test_a_disk_that_fills_while_a_file_is_written_names_the_file_and_the_reason(
    tmp_path, monkeypatch, capsys
):
    backup_dir = a_restorable_backup(tmp_path, monkeypatch)

    def full(descriptor):
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))

    monkeypatch.setattr(restore_module.os, "fsync", full)

    assert exit_code_of(lambda: restore([str(backup_dir), str(into(tmp_path))])) == 1

    err = capsys.readouterr().err
    assert "moy-restore: graph.rl could not be written" in err
    assert "No space left on device" in err
    assert "Free space" in err
    assert not into(tmp_path).exists()
    assert not into(tmp_path).with_name("into.partial").exists()


@pytest.mark.parametrize("leaving", [SystemExit(3), GeneratorExit()])
def test_system_exit_and_generator_exit_are_raised_again_after_a_restore_s_removal(
    tmp_path, monkeypatch, leaving
):
    backup_dir = a_restorable_backup(tmp_path, monkeypatch)

    def leave(*args, **kwargs):
        raise leaving

    monkeypatch.setattr(restore_module, "_write_pass", leave)

    with pytest.raises(type(leaving)) as raised:
        restore_backup(IngestSettings(), backup_dir, into(tmp_path))

    assert raised.value is leaving
    assert not into(tmp_path).with_name("into.partial").exists()


# Amendment A7: every directory the run made is synced before it is named.


def directories_cannot_be_synced(monkeypatch) -> None:
    """The system refuses to sync any directory, and syncs a file as before."""
    real_fsync = os.fsync

    def failing(descriptor):
        if stat.S_ISDIR(os.fstat(descriptor).st_mode):
            raise OSError(errno.EIO, os.strerror(errno.EIO))
        return real_fsync(descriptor)

    monkeypatch.setattr(os, "fsync", failing)


def test_a_directory_that_cannot_be_synced_is_an_io_failure_that_names_it(
    tmp_path, monkeypatch, capsys
):
    """The deepest directory is the first the run syncs, and here it refuses: nothing is named a backup."""
    settings = sources(tmp_path)
    (settings.data_dir / "sub" / "deep").mkdir(parents=True)
    (settings.data_dir / "sub" / "deep" / "note.txt").write_bytes(b"note")
    stub_engine(monkeypatch)
    directories_cannot_be_synced(monkeypatch)
    at_the_command_line(monkeypatch, settings)

    assert exit_code_of(lambda: backup([str(destination(tmp_path))])) == 1

    err = capsys.readouterr().err
    assert err.startswith(
        "moy-backup: sub/deep could not be synced: Input/output error\n"
    )
    assert "Hint: Run the backup again" in err
    assert SENTINEL not in err
    assert not destination(tmp_path).exists()
    assert not partial_of(destination(tmp_path)).exists()


def test_a_directory_a_restore_cannot_sync_is_an_io_failure_that_names_it(
    tmp_path, monkeypatch, capsys
):
    backup_dir = a_nested_backup(tmp_path, monkeypatch)
    directories_cannot_be_synced(monkeypatch)

    assert exit_code_of(lambda: restore([str(backup_dir), str(into(tmp_path))])) == 1

    err = capsys.readouterr().err
    assert err.startswith(
        "moy-restore: sub/deep could not be synced: Input/output error\n"
    )
    assert "Hint: Run the restore again" in err
    assert not into(tmp_path).exists()
    assert not into(tmp_path).with_name("into.partial").exists()


def test_a_parent_that_cannot_be_synced_takes_the_name_off_again(
    tmp_path, monkeypatch, capsys
):
    """After the rename only the parent is left to sync. When it refuses, the name is not on disk, so it is taken off, and the run removes what it made as after any failure."""
    settings = sources(tmp_path)
    stub_engine(monkeypatch)
    seen = record_durability(monkeypatch)
    real_fsync = os.fsync

    def failing(descriptor):
        if seen["paths"].get(descriptor) == destination(tmp_path).parent:
            raise OSError(errno.EIO, os.strerror(errno.EIO))
        return real_fsync(descriptor)

    monkeypatch.setattr(os, "fsync", failing)
    at_the_command_line(monkeypatch, settings)

    assert exit_code_of(lambda: backup([str(destination(tmp_path))])) == 1

    err = capsys.readouterr().err
    assert err.startswith(
        "moy-backup: The destination's parent could not be synced: Input/output error\n"
    )
    assert not destination(tmp_path).exists()
    assert not partial_of(destination(tmp_path)).exists()
    assert [entry.name for entry in tmp_path.iterdir()] == ["data"]


def test_a_restore_whose_parent_cannot_be_synced_takes_the_name_off_again(
    tmp_path, monkeypatch, capsys
):
    backup_dir = a_nested_backup(tmp_path, monkeypatch)
    seen = record_durability(monkeypatch)
    real_fsync = os.fsync

    def failing(descriptor):
        if seen["paths"].get(descriptor) == into(tmp_path).parent:
            raise OSError(errno.EIO, os.strerror(errno.EIO))
        return real_fsync(descriptor)

    monkeypatch.setattr(os, "fsync", failing)

    assert exit_code_of(lambda: restore([str(backup_dir), str(into(tmp_path))])) == 1

    err = capsys.readouterr().err
    assert err.startswith(
        "moy-restore: The destination's parent could not be synced: Input/output error\n"
    )
    assert not into(tmp_path).exists()
    assert not into(tmp_path).with_name("into.partial").exists()


def test_a_name_that_cannot_be_taken_off_again_is_said_to_be_left_in_place(
    tmp_path, monkeypatch, capsys
):
    """The parent's sync fails and the name sticks: the one state a run can leave a destination behind in, and it says so, so that nobody takes it for a backup."""
    settings = sources(tmp_path)
    stub_engine(monkeypatch)
    seen = record_durability(monkeypatch)
    target = destination(tmp_path)
    real_fsync, real_rename = os.fsync, os.rename

    def failing(descriptor):
        if seen["paths"].get(descriptor) == target.parent:
            raise OSError(errno.EIO, os.strerror(errno.EIO))
        return real_fsync(descriptor)

    def refusing(source, new, *args, **kwargs):
        if Path(os.fspath(source)) == target:
            raise OSError(errno.EIO, os.strerror(errno.EIO), str(source))
        return real_rename(source, new, *args, **kwargs)

    monkeypatch.setattr(os, "fsync", failing)
    monkeypatch.setattr(os, "rename", refusing)
    at_the_command_line(monkeypatch, settings)

    assert exit_code_of(lambda: backup([str(target)])) == 1

    err = capsys.readouterr().err
    assert err == (
        f"moy-backup: {target.name} was named, its name could not be made on disk, "
        f"and it could not be taken off again: {target.name} is left in place, and "
        "is not a backup\n"
        f"Hint: Remove {target.name} by hand, then run the backup again\n"
    )
    assert target.is_dir()
    assert not partial_of(target).exists()


def test_a_restore_name_that_cannot_be_taken_off_again_is_said_to_be_left_in_place(
    tmp_path, monkeypatch, capsys
):
    backup_dir = a_nested_backup(tmp_path, monkeypatch)
    seen = record_durability(monkeypatch)
    target = into(tmp_path)
    real_fsync, real_rename = os.fsync, os.rename

    def failing(descriptor):
        if seen["paths"].get(descriptor) == target.parent:
            raise OSError(errno.EIO, os.strerror(errno.EIO))
        return real_fsync(descriptor)

    def refusing(source, new, *args, **kwargs):
        if Path(os.fspath(source)) == target:
            raise OSError(errno.EIO, os.strerror(errno.EIO), str(source))
        return real_rename(source, new, *args, **kwargs)

    monkeypatch.setattr(os, "fsync", failing)
    monkeypatch.setattr(os, "rename", refusing)

    assert exit_code_of(lambda: restore([str(backup_dir), str(target)])) == 1

    err = capsys.readouterr().err
    assert err == (
        f"moy-restore: {target.name} was named, its name could not be made on disk, "
        f"and it could not be taken off again: {target.name} is left in place, and "
        "is not a backup\n"
        f"Hint: Remove {target.name} by hand, then run the restore again\n"
    )
    assert target.is_dir()
    assert not target.with_name("into.partial").exists()


def test_a_directory_the_walk_cannot_read_is_refused_rather_than_skipped(
    tmp_path, monkeypatch, capsys
):
    """A directory the walk could not read would have gone unsynced and unsaid: the run refuses instead."""
    settings = sources(tmp_path)
    (settings.data_dir / "sub").mkdir()
    (settings.data_dir / "sub" / "note.txt").write_bytes(b"note")
    stub_engine(monkeypatch)
    partial = partial_of(destination(tmp_path))
    real_scandir = os.scandir

    def refusing(path, *args, **kwargs):
        if not isinstance(path, int) and Path(os.fspath(path)) == partial / "sub":
            raise PermissionError(errno.EACCES, "Permission denied", str(path))
        return real_scandir(path, *args, **kwargs)

    monkeypatch.setattr(os, "scandir", refusing)
    at_the_command_line(monkeypatch, settings)

    assert exit_code_of(lambda: backup([str(destination(tmp_path))])) == 1

    err = capsys.readouterr().err
    assert "moy-backup: sub could not be written or read back: Permission denied" in err
    assert SENTINEL not in err
    assert not destination(tmp_path).exists()
    assert not partial_of(destination(tmp_path)).exists()
