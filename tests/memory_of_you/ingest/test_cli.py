"""Tests for memory_of_you.ingest.cli: the command called in-process, with its exit code and the report it prints."""

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest

from memory_of_you.graph import GraphError
from memory_of_you.ingest import IngestSettings, open_journal
from memory_of_you.ingest.cli import main
from tests.memory_of_you.fakes.graph import FakeGraph
from tests.memory_of_you.ingest.test_runner import (
    one_chat,
    planned_episodes,
    spaced_out,
    two_chats,
    write_export,
)


@pytest.fixture(autouse=True)
def data_dir_under_tmp_path(tmp_path, monkeypatch):
    """The data directory under `tmp_path`, and no MOY_* variable from the shell."""
    for name in list(os.environ):
        if name.startswith("MOY_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("MOY_DATA_DIR", str(tmp_path / "data"))


def opened_with(graph: FakeGraph):
    """A stand-in for `open_graph` that hands out `graph` and opens nothing."""

    @asynccontextmanager
    async def open(settings) -> AsyncIterator[FakeGraph]:
        yield graph

    return open


def refusing_with(error: BaseException):
    """A stand-in for `open_graph` that fails on entry with `error`, as a graph that cannot be opened does."""

    @asynccontextmanager
    async def open(settings) -> AsyncIterator[FakeGraph]:
        raise error
        # Never reached: it makes this an async generator.
        yield None

    return open


# ---- A dry run ----


def test_a_dry_run_prints_ids_and_counts_and_exits_0(tmp_path, capsys):
    export_dir = write_export(tmp_path, two_chats())

    code = main([str(export_dir), "--dry-run"])

    assert code == 0
    assert capsys.readouterr().out == (
        "         Chat  Kind                Messages  Episodes  Done  Failed\n"
        "          123  private_supergroup        45         3     0       0\n"
        "         -100  public_channel             7         1     0       0\n"
        "Dry run: 52 messages in 4 episodes, nothing written\n"
    )
    assert not (tmp_path / "data").exists()


# ---- A real run ----


def test_a_reconciled_run_prints_its_counts_and_exits_0(tmp_path, capsys, monkeypatch):
    export_dir = write_export(tmp_path, two_chats())
    monkeypatch.setattr("memory_of_you.ingest.cli.open_graph", opened_with(FakeGraph()))

    code = main([str(export_dir)])

    assert code == 0
    assert capsys.readouterr().out == (
        "         Chat  Kind                Messages  Episodes  Done  Failed\n"
        "          123  private_supergroup        45         3     3       0\n"
        "         -100  public_channel             7         1     1       0\n"
        "Reconciled: yes, 52 messages in 4 episodes\n"
    )


def test_a_run_that_finishes_with_a_failed_episode_exits_1(
    tmp_path, capsys, monkeypatch
):
    export_dir = write_export(tmp_path, one_chat(spaced_out(10)))
    graph = FakeGraph()
    graph.failing.add(planned_episodes(export_dir, IngestSettings())[6].uuid)
    monkeypatch.setattr("memory_of_you.ingest.cli.open_graph", opened_with(graph))

    code = main([str(export_dir)])

    assert code == 1
    assert capsys.readouterr().out.endswith(
        "          123  private_supergroup        10        10     9       1\n"
        "Reconciled: no, 9 of 10 messages\n"
    )


def test_retry_failed_sends_an_episode_that_is_out_of_attempts_again(
    tmp_path, capsys, monkeypatch
):
    export_dir = write_export(tmp_path, one_chat(spaced_out(10)))
    graph = FakeGraph()
    graph.failing.add(planned_episodes(export_dir, IngestSettings())[6].uuid)
    monkeypatch.setattr("memory_of_you.ingest.cli.open_graph", opened_with(graph))
    for _ in range(3):
        assert main([str(export_dir)]) == 1
    graph.failing.clear()

    assert main([str(export_dir)]) == 1
    assert main([str(export_dir), "--retry-failed"]) == 0
    assert capsys.readouterr().out.endswith(
        "Reconciled: yes, 10 messages in 10 episodes\n"
    )


# ---- A run that cannot start ----


def test_an_export_that_cannot_be_read_exits_2_and_says_why_on_stderr(tmp_path, capsys):
    code = main([str(tmp_path / "nowhere"), "--dry-run"])

    assert code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "moy-ingest: The export folder holds no result.json\n"
        "Hint: Point at the folder Telegram Desktop wrote\n"
    )
    assert not (tmp_path / "data").exists()


def test_a_journal_of_another_export_exits_2(tmp_path, capsys):
    with open_journal(IngestSettings(), "another export"):
        pass
    export_dir = write_export(tmp_path, two_chats())

    code = main([str(export_dir)])

    assert code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.splitlines() == [
        "moy-ingest: The journal belongs to another export",
        (
            f"Hint: Remove {tmp_path / 'data' / 'ingest.db'} and"
            f" {tmp_path / 'data' / 'graph.rl'} to start over"
        ),
    ]


def test_a_graph_that_cannot_be_opened_exits_2(tmp_path, capsys, monkeypatch):
    export_dir = write_export(tmp_path, two_chats())
    monkeypatch.setattr(
        "memory_of_you.ingest.cli.open_graph",
        refusing_with(
            GraphError(
                "GRAPH_OPEN_FAILED",
                "Opening the graph failed (OSError).",
                "OSError",
                "Check that this user can write where the graph lives, and that nothing else stands in its place.",
            )
        ),
    )

    code = main([str(export_dir)])

    assert code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "moy-ingest: Opening the graph failed (OSError).\n"
        "Hint: Check that this user can write where the graph lives, and that nothing else stands in its place.\n"
    )
    assert not (tmp_path / "data" / "ingest.db").exists()


def test_a_setting_with_a_value_it_cannot_take_exits_2(tmp_path, capsys, monkeypatch):
    export_dir = write_export(tmp_path, two_chats())
    monkeypatch.setenv("MOY_LOG_LEVEL", "verbose")

    code = main([str(export_dir), "--dry-run"])

    assert code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "moy-ingest: A setting has a value it cannot take\nHint: Check MOY_LOG_LEVEL\n"
    )
    assert not (tmp_path / "data").exists()


def test_a_call_with_no_folder_cannot_start():
    with pytest.raises(SystemExit) as stopped:
        main([])

    assert stopped.value.code == 2
