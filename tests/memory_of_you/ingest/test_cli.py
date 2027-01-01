"""Tests for memory_of_you.ingest.cli: the command called in-process, with its exit code and the report it prints."""

import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

from memory_of_you.graph import GraphError
from memory_of_you.ingest import (
    ChatProgress,
    IngestSettings,
    open_journal,
)
from memory_of_you.ingest.cli import IngestReport, main
from memory_of_you.ollama import OllamaStatus
from tests.memory_of_you.fakes.graph import FakeGraph
from tests.memory_of_you.ingest.test_runner import (
    burst,
    one_chat,
    planned_episodes,
    spaced_out,
    two_chats,
    write_export,
)
from tests.memory_of_you.telegram_export import fixtures

BOTH_MODELS = ("deepseek-r1:7b", "nomic-embed-text")
CHECKED = ("check", BOTH_MODELS)


class PreFlight:
    """Stands in for the three steps of a real run's pre-flight: the process preparation, the Ollama check and the graph opener. `calls` notes each one as it comes."""

    def __init__(self) -> None:
        self.calls: list[object] = []
        self.reachable = True
        self.missing: tuple[str, ...] = ()
        self.open_error: BaseException | None = None
        self.graph = FakeGraph()

    def prepare(self, settings) -> None:
        self.calls.append("prepare")

    def check(self, settings, models=()) -> OllamaStatus:
        """Answer as `check_ollama` would: an Ollama that does not answer lacks every model asked for."""
        self.calls.append(("check", tuple(models)))
        if not self.reachable:
            return OllamaStatus(False, None, frozenset(), tuple(models))
        installed = frozenset(models) - frozenset(self.missing)
        return OllamaStatus(True, "0.0.0", installed, self.missing)

    @asynccontextmanager
    async def open(self, settings) -> AsyncIterator[FakeGraph]:
        if self.open_error is not None:
            raise self.open_error
        self.calls.append("open")
        yield self.graph


@pytest.fixture
def pre_flight(monkeypatch) -> PreFlight:
    """Every step of a real run's pre-flight stands in for the real one, inside the command line's own names."""
    flight = PreFlight()
    monkeypatch.setattr("memory_of_you.ingest.cli.prepare_process", flight.prepare)
    monkeypatch.setattr("memory_of_you.ingest.cli.check_ollama", flight.check)
    monkeypatch.setattr("memory_of_you.ingest.cli.open_graph", flight.open)
    return flight


@pytest.fixture(autouse=True)
def data_dir_under_tmp_path(tmp_path, monkeypatch):
    """The data directory under `tmp_path`, and no MOY_* variable from the shell."""
    for name in list(os.environ):
        if name.startswith("MOY_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("MOY_DATA_DIR", str(tmp_path / "data"))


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


def test_a_dry_run_prepares_nothing_checks_no_ollama_and_opens_no_graph(
    tmp_path, capsys, pre_flight
):
    export_dir = write_export(tmp_path, two_chats())

    assert main([str(export_dir), "--dry-run"]) == 0

    assert pre_flight.calls == []


# ---- A real run ----


def test_a_reconciled_run_prints_its_counts_and_exits_0(tmp_path, capsys, pre_flight):
    export_dir = write_export(tmp_path, two_chats())

    code = main([str(export_dir)])

    assert code == 0
    assert capsys.readouterr().out == (
        "         Chat  Kind                Messages  Episodes  Done  Failed\n"
        "          123  private_supergroup        45         3     3       0\n"
        "         -100  public_channel             7         1     1       0\n"
        "Reconciled: yes, 52 messages in 4 episodes\n"
    )


def test_a_real_run_prepares_the_process_checks_ollama_then_opens_the_graph(
    tmp_path, capsys, pre_flight
):
    export_dir = write_export(tmp_path, two_chats())

    assert main([str(export_dir)]) == 0

    assert pre_flight.calls == ["prepare", CHECKED, "open"]


def test_a_run_that_finishes_with_a_failed_episode_exits_1(
    tmp_path, capsys, pre_flight
):
    export_dir = write_export(tmp_path, one_chat(spaced_out(10)))
    pre_flight.graph.failing.add(planned_episodes(export_dir, IngestSettings())[6].uuid)

    code = main([str(export_dir)])

    assert code == 1
    assert capsys.readouterr().out.endswith(
        "          123  private_supergroup        10        10     9       1\n"
        "Reconciled: no, 9 of 10 messages\n"
    )


def test_retry_failed_sends_an_episode_that_is_out_of_attempts_again(
    tmp_path, capsys, pre_flight
):
    export_dir = write_export(tmp_path, one_chat(spaced_out(10)))
    pre_flight.graph.failing.add(planned_episodes(export_dir, IngestSettings())[6].uuid)
    for _ in range(3):
        assert main([str(export_dir)]) == 1
    pre_flight.graph.failing.clear()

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


def test_a_journal_of_another_export_exits_2(tmp_path, capsys, pre_flight):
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
            f" {tmp_path / 'data' / 'graph.rl'} to start over, or run again with"
            " --catch-up to add what this export holds that is new"
        ),
    ]


def test_a_journal_written_under_other_episode_limits_exits_2(
    tmp_path, capsys, pre_flight, monkeypatch
):
    export_dir = write_export(tmp_path, two_chats())
    assert main([str(export_dir)]) == 0
    capsys.readouterr()
    sent = list(pre_flight.graph.calls)
    monkeypatch.setenv("MOY_EPISODE_MAX_MESSAGES", "10")

    code = main([str(export_dir)])

    assert code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.splitlines() == [
        (
            "moy-ingest: The journal was written under 20 messages, 4000 characters,"
            " 24 hours, and this run's are 10 messages, 4000 characters, 24 hours"
        ),
        (
            f"Hint: Remove {tmp_path / 'data' / 'ingest.db'} and"
            f" {tmp_path / 'data' / 'graph.rl'} to start over, or run again with"
            " the limits the journal was written under"
        ),
    ]
    assert pre_flight.graph.calls == sent


def test_after_a_refused_run_the_command_line_takes_the_journal_s_limits_again(
    tmp_path, capsys, pre_flight, monkeypatch
):
    export_dir = write_export(tmp_path, two_chats())
    assert main([str(export_dir)]) == 0
    monkeypatch.setenv("MOY_EPISODE_MAX_MESSAGES", "10")
    assert main([str(export_dir)]) == 2
    monkeypatch.delenv("MOY_EPISODE_MAX_MESSAGES")
    capsys.readouterr()
    sent = len(pre_flight.graph.calls)

    code = main([str(export_dir)])

    assert code == 0
    assert capsys.readouterr().out.endswith(
        "Reconciled: yes, 52 messages in 4 episodes\n"
    )
    assert len(pre_flight.graph.calls) == sent


def test_a_graph_that_cannot_be_opened_exits_2(tmp_path, capsys, pre_flight):
    export_dir = write_export(tmp_path, two_chats())
    pre_flight.open_error = GraphError(
        "GRAPH_OPEN_FAILED",
        "Opening the graph failed (OSError).",
        "OSError",
        "Check that this user can write where the graph lives, and that nothing else stands in its place.",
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


def test_a_real_run_stops_with_2_when_ollama_does_not_answer(
    tmp_path, capsys, pre_flight
):
    export_dir = write_export(tmp_path, two_chats())
    pre_flight.reachable = False

    code = main([str(export_dir)])

    assert code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "moy-ingest: Ollama does not answer at http://127.0.0.1:11434\n"
        "Hint: Start Ollama, or point MOY_OLLAMA_URL at the computer it runs on\n"
    )
    assert pre_flight.calls == ["prepare", CHECKED]
    assert pre_flight.graph.calls == []
    assert not (tmp_path / "data").exists()


@pytest.mark.parametrize(
    ("missing", "lines"),
    [
        (
            ("nomic-embed-text",),
            [
                "moy-ingest: Ollama is missing nomic-embed-text",
                "Hint: ollama pull nomic-embed-text",
            ],
        ),
        (
            BOTH_MODELS,
            [
                "moy-ingest: Ollama is missing deepseek-r1:7b, nomic-embed-text",
                "Hint: ollama pull deepseek-r1:7b; ollama pull nomic-embed-text",
            ],
        ),
    ],
)
def test_a_real_run_stops_with_2_and_names_a_model_ollama_lacks(
    tmp_path, capsys, pre_flight, missing, lines
):
    export_dir = write_export(tmp_path, two_chats())
    pre_flight.missing = missing

    code = main([str(export_dir)])

    assert code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.splitlines() == lines
    assert pre_flight.calls == ["prepare", CHECKED]
    assert pre_flight.graph.calls == []
    assert not (tmp_path / "data").exists()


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


# ---- Privacy ----


def test_no_log_record_or_output_line_carries_a_marker_after_a_command_line_call(
    tmp_path, capsys, caplog, pre_flight
):
    export_dir = write_export(tmp_path, one_chat(spaced_out(10)))
    pre_flight.graph.failing.add(planned_episodes(export_dir, IngestSettings())[6].uuid)
    caplog.set_level(logging.DEBUG)

    assert main([str(export_dir)]) == 1

    # The markers were there to leak: each is in what the graph was given.
    assert all(
        marker in call.body
        for call in pre_flight.graph.calls
        for marker in fixtures.MARKERS
    )
    captured = capsys.readouterr()
    for marker in fixtures.MARKERS:
        assert marker not in caplog.text
        assert marker not in captured.out
        assert marker not in captured.err


# ---- Task 13: the three media lines, and the third model ----


def media_report(**overrides) -> IngestReport:
    """A Telegram-shaped report whose media step read one of everything; the report's own fields come along in `overrides`."""
    from memory_of_you.media.reader import MediaAccount

    row = {
        "chats": (
            ChatProgress(123, "private_supergroup", 3, 1, 1, 0),
            ChatProgress(-100, "public_channel", 7, 3, 3, 0),
        ),
        "episodes_done": 4,
        "episodes_failed": 0,
        "is_reconciled": True,
        "storage_form": "file",
        "owner_known": True,
        "was_dry_run": False,
        "_done_messages": 10,
        "export_messages": 10,
    }
    row_overrides = {name: value for name, value in overrides.items() if name in row}
    row.update(row_overrides)

    fields = {
        "documents": 2,
        "pieces": 5,
        "episodes": 2,
        "episodes_done": 2,
        "episodes_failed": 0,
        "documents_not_read": {"not included": 3, "other kind": 1},
        "voice_notes": 4,
        "voice_seconds": 120,
        "voice_cut": 1,
        "voice_not_read": {"in the graph": 2, "not Ogg": 1},
        "photos": 3,
        "photos_not_read": {"in the graph": 5},
    }
    for name, value in overrides.items():
        if name not in row:
            fields[name] = value
    return IngestReport(**row, media=MediaAccount(**fields))


def test_the_three_lines_of_a_real_run():
    from memory_of_you.ingest.cli import _report

    lines = _report(media_report()).splitlines()
    assert (
        "Media: 2 documents read, 5 pieces in 2 episodes, 2 done, 0 failed; 4 not read: not included 3, other kind 1"
        in lines
    )
    assert (
        "Voice notes: 4 read, 120 seconds, 1 cut at the cap; 3 not read: in the graph 2, not Ogg 1"
        in lines
    )
    assert "Photos: 3 described; 5 not read: in the graph 5" in lines
    # Before the last one.
    assert lines[-1].startswith("Reconciled") or lines[-1].startswith("Dry run")


def test_the_three_lines_of_a_dry_run_say_to_read():
    from memory_of_you.ingest.cli import _report

    lines = _report(media_report(was_dry_run=True, is_reconciled=False)).splitlines()
    assert (
        "Media: 2 documents read, 5 pieces; 4 not read: not included 3, other kind 1"
        in lines
    )
    assert (
        "Voice notes: 4 to read, 120 seconds, 1 over the cap; 3 not read: in the graph 2, not Ogg 1"
        in lines
    )
    assert "Photos: 3 to read; 5 not read: in the graph 5" in lines


def test_a_line_is_left_out_when_its_kind_is_not_in_the_export():
    from memory_of_you.ingest.cli import _report

    lines = _report(
        media_report(
            documents=0,
            pieces=0,
            episodes=0,
            episodes_done=0,
            documents_not_read={},
            voice_notes=0,
            voice_seconds=0,
            voice_cut=0,
            voice_not_read={},
            photos=0,
            photos_not_read={},
        )
    ).splitlines()

    assert not any(line.startswith("Media:") for line in lines)
    assert not any(line.startswith("Voice notes:") for line in lines)
    assert not any(line.startswith("Photos:") for line in lines)


def test_the_not_read_half_is_left_out_when_nothing_was():
    from memory_of_you.ingest.cli import _report

    lines = _report(
        media_report(documents_not_read={}, voice_not_read={}, photos_not_read={})
    ).splitlines()

    assert "Media: 2 documents read, 5 pieces in 2 episodes, 2 done, 0 failed" in lines
    assert "Voice notes: 4 read, 120 seconds, 1 cut at the cap" in lines
    assert "Photos: 3 described" in lines


def test_the_last_line_counts_a_documents_pieces(tmp_path):
    from memory_of_you.ingest.cli import _report

    lines = _report(media_report(was_dry_run=True, is_reconciled=False)).splitlines()
    # Two chats of 3 and 7 parsed messages, plus 5 pieces.
    assert "Dry run: 15 messages in 4 episodes, nothing written" in lines


def test_a_media_error_exits_2_with_nothing_on_stdout(tmp_path, pre_flight, capsys):
    data_dir = Path(os.environ["MOY_DATA_DIR"])
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "media-cache.db").write_bytes(b"not a database")
    export_dir = write_export(tmp_path, one_chat(spaced_out(3)))

    code = main([str(export_dir)])

    out, err = capsys.readouterr()
    assert code == 2
    assert out == ""
    assert "The media cache cannot be used" in err


def test_the_pre_flight_looks_for_the_vision_model_when_one_is_named(
    tmp_path, pre_flight, monkeypatch
):
    monkeypatch.setenv("MOY_MEDIA_VISION_MODEL", "qwen3-vl:4b-instruct-q4_K_M")
    export_dir = write_export(tmp_path, one_chat(burst(3)))

    main([str(export_dir)])

    assert pre_flight.calls[1] == (
        "check",
        ("deepseek-r1:7b", "nomic-embed-text", "qwen3-vl:4b-instruct-q4_K_M"),
    )


def test_a_missing_vision_model_is_refused_with_its_pull(
    tmp_path, pre_flight, monkeypatch, capsys
):
    monkeypatch.setenv("MOY_MEDIA_VISION_MODEL", "qwen3-vl:4b-instruct-q4_K_M")
    pre_flight.missing = ("qwen3-vl:4b-instruct-q4_K_M",)
    export_dir = write_export(tmp_path, one_chat(burst(3)))

    code = main([str(export_dir)])
    _out, err = capsys.readouterr()

    assert code == 2
    assert "ollama pull qwen3-vl:4b-instruct-q4_K_M" in err
    assert "qwen3-vl:4b-instruct-q4_K_M" in err
