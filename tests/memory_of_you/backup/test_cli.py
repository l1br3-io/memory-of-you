"""The command line's refusals: `moy-backup` speaks the envelope `moy-ingest` uses, and a command that cannot begin leaves nothing behind."""

import pytest

from memory_of_you.backup.cli import backup


def test_a_setting_with_a_value_it_cannot_take_is_refused_with_the_field_named(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("MOY_EPISODE_MAX_MESSAGES", "not-a-number")

    assert backup([str(tmp_path / "backup")]) == 2

    err = capsys.readouterr().err
    assert err.startswith("moy-backup: ")
    assert "MOY_EPISODE_MAX_MESSAGES" in err
    assert "not-a-number" not in err
    assert not (tmp_path / "backup").exists()


def test_a_refusal_names_itself_and_carries_its_hint(tmp_path, capsys):
    assert backup([str(tmp_path / "backup")]) == 2

    err = capsys.readouterr().err
    assert err.startswith("moy-backup: ")
    assert "Hint: " in err
    assert not (tmp_path / "backup").exists()


def test_no_arguments_exits_2(capsys):
    with pytest.raises(SystemExit) as exit:
        backup([])

    assert exit.value.code == 2
    assert "destination" in capsys.readouterr().err


def test_a_missing_destination_argument_exits_2(capsys):
    with pytest.raises(SystemExit) as exit:
        backup(["--dry-run"])

    assert exit.value.code == 2
    assert "destination" in capsys.readouterr().err
