"""The report of a run whose reading carries an account, then the run of the files source itself (SPEC-local-files.md, Tasks 4 and 10): the account's lines before the report's last line, only what holds something, the row widened for a file's id, and a files run planned, written, reconciled, resumed and refused."""

import asyncio
import sqlite3

import pytest

from memory_of_you.files import FILES
from memory_of_you.ingest import IngestError, IngestSettings
from memory_of_you.ingest.cli import _report
from memory_of_you.ingest.episodes import plan_chat
from memory_of_you.ingest.journal import SOURCE_KEY
from memory_of_you.ingest.runner import ChatProgress, IngestReport, run_ingest
from memory_of_you.ingest.source import Account, Characters
from tests.memory_of_you.fakes.graph import FakeGraph
from tests.memory_of_you.ingest.test_cli import data_dir_under_tmp_path as cli_data_dir
from tests.memory_of_you.ingest.test_cli import pre_flight as cli_pre_flight
from tests.memory_of_you.ingest.test_runner import NoGraph, everything_under

# The command line's own fixtures, under the names its tests ask for them by.
pre_flight = cli_pre_flight
data_dir_under_tmp_path = cli_data_dir


def meta(journal_file) -> dict[str, str]:
    reader = sqlite3.connect(journal_file)
    try:
        return dict(reader.execute("SELECT key, value FROM meta").fetchall())
    finally:
        reader.close()


ROW = "         Chat  Kind                Messages  Episodes  Done  Failed"


def report(**overrides) -> IngestReport:
    """A reconciled Telegram-shaped report, with overrides as asked."""
    defaults = {
        "chats": (ChatProgress(123, "private_chat", 2, 1, 1, 0),),
        "episodes_done": 1,
        "episodes_failed": 0,
        "is_reconciled": True,
        "storage_form": "file",
        "owner_known": True,
        "was_dry_run": False,
        "_done_messages": 2,
    }
    return IngestReport(**{**defaults, **overrides})


# ---- The account's lines ----


def test_an_empty_account_prints_nothing_more():
    assert _report(report()).splitlines() == [
        ROW,
        "          123  private_chat               2         1     1       0",
        "Reconciled: yes, 2 messages in 1 episodes",
    ]


def test_an_account_that_holds_something_prints_all_four_lines_before_the_last():
    account = Account(
        skipped=(("hidden", 5),),
        characters=Characters(placed=1234567, whitespace=89012, separators=456),
        not_placed=(("deleted text", 200),),
        parts_not_read=(("header", 3),),
        notes=12,
    )

    lines = _report(report(account=account)).splitlines()

    assert lines[-1] == "Reconciled: yes, 2 messages in 1 episodes"
    assert lines[-5:] == [
        "Files: 1 read, 5 not read: hidden 5",
        (
            "Characters: 1234567 placed, 89012 whitespace, 456 separators,"
            " 200 not placed (deleted text 200)"
        ),
        "Parts not read: 3 (header 3)",
        "Parser notes: 12, counted and not shown",
        "Reconciled: yes, 2 messages in 1 episodes",
    ]


@pytest.mark.parametrize(
    "account,expected",
    [
        (
            Account(skipped=(("link", 2),), characters=Characters()),
            ["Files: 1 read, 2 not read: link 2"],
        ),
        (
            Account(characters=Characters(placed=10, whitespace=2, separators=1)),
            ["Characters: 10 placed, 2 whitespace, 1 separators"],
        ),
        (
            Account(characters=Characters(), not_placed=(("field code", 30),)),
            [
                "Characters: 0 placed, 0 whitespace, 0 separators, 30 not placed (field code 30)"
            ],
        ),
        (
            Account(parts_not_read=(("comments", 1),), notes=0),
            ["Parts not read: 1 (comments 1)"],
        ),
        (Account(notes=7), ["Parser notes: 7, counted and not shown"]),
    ],
    ids=[
        "only-skipped",
        "characters-with-nothing-not-placed",
        "only-not-placed",
        "only-parts",
        "only-notes",
    ],
)
def test_only_what_holds_something_prints(account, expected):
    lines = _report(report(account=account)).splitlines()

    assert lines[2:-1] == expected


def test_a_dry_run_prints_the_account_before_its_own_last_line():
    account = Account(skipped=(("unknown kind", 3),))
    dry = report(
        was_dry_run=True,
        is_reconciled=False,
        account=account,
    )

    assert _report(dry).splitlines()[-2:] == [
        "Files: 1 read, 3 not read: unknown kind 3",
        "Dry run: 2 messages in 1 episodes, nothing written",
    ]


# ---- The row widens for a file's id ----


def test_a_row_is_thirteen_wide_while_an_id_fits():
    assert _report(report()).splitlines()[0] == ROW


def test_a_row_widens_to_the_longest_id_with_its_header():
    widened = report(chats=(ChatProgress(283194772910700, "text", 2, 1, 1, 0),))

    lines = _report(widened).splitlines()
    assert lines[0] == (
        "           Chat  Kind                Messages  Episodes  Done  Failed"
    )
    assert lines[1] == (
        "283194772910700  text                       2         1     1       0"
    )


# ---- The run of the files source (Task 10) ----


def files_folder(tmp_path) -> object:
    """A folder of two files that give text and one that gives none."""
    folder = tmp_path / "the folder"
    (folder / "notes").mkdir(parents=True)
    (folder / "notes" / "ideas.md").write_text(
        "the train\n\nthe seats", encoding="utf-8"
    )
    (folder / "read me.txt").write_text("book the seats", encoding="utf-8")
    (folder / "empty.txt").write_text("", encoding="utf-8")
    return folder


def files_settings(data_dir, **overrides) -> IngestSettings:
    return IngestSettings(data_dir=data_dir, **overrides)


def files_run(folder, settings, graph, **options):
    return asyncio.run(
        run_ingest(folder, settings, graph=graph, source=FILES, **options)
    )


def test_a_files_run_plans_writes_and_reconciles_as_for_any_source(tmp_path):
    folder = files_folder(tmp_path)
    data = tmp_path / "data"
    graph = FakeGraph()

    report = files_run(folder, files_settings(data), graph)

    (notes, readme) = sorted(
        FILES.read(folder, files_settings(data)).export.chats,
        key=lambda chat: chat.path,
    )
    assert report.chats == (
        ChatProgress(notes.id, "text", 2, 1, 1, 0),
        ChatProgress(readme.id, "text", 1, 1, 1, 0),
    )
    assert report.is_reconciled is True
    assert report.ingested_messages() == 3
    assert {call.form for call in graph.calls} == {"document"}
    assert sorted(call.name for call in graph.calls) == sorted(
        plan.name
        for chat in FILES.read(folder, files_settings(data)).export.chats
        for plan in plan_chat(
            chat,
            FILES.read(folder, files_settings(data)).export.messages(chat.id),
            files_settings(data),
            FILES,
        )
    )
    assert meta(data / "ingest-files.db")[SOURCE_KEY] == "files"
    assert not (data / "ingest.db").exists()


def test_a_file_s_episode_has_the_header_the_lines_the_name_and_the_description(
    tmp_path,
):
    from datetime import UTC, datetime

    folder = tmp_path / "the folder"
    (folder / "notes").mkdir(parents=True)
    (folder / "notes" / "ideas.md").write_text("the train", encoding="utf-8")
    graph = FakeGraph()

    files_run(folder, files_settings(tmp_path / "data"), graph)

    (call,) = graph.calls
    header, *lines = call.body.split("\n")
    (document,) = FILES.read(folder, files_settings(tmp_path / "data")).export.chats
    assert header == f"# File {document.id}: notes/ideas.md (text)"
    assert lines == [f"[c={document.id} m=1 s=files from=text] the train"]
    assert call.name == f"files:{document.id}#0:1-1"
    assert call.source_description == f"File {document.id}"
    assert call.reference_time == datetime(1970, 1, 1, tzinfo=UTC)


def test_a_file_with_no_text_has_no_row_and_no_episode(tmp_path):
    folder = tmp_path / "the folder"
    folder.mkdir()
    (folder / "empty.txt").write_text("", encoding="utf-8")
    (folder / "kept.txt").write_text("kept", encoding="utf-8")
    graph = FakeGraph()

    report = files_run(folder, files_settings(tmp_path / "data"), graph)

    (row,) = report.chats
    assert row.kind == "text"
    assert len(graph.calls) == 1
    assert report.is_reconciled is True


def test_a_second_files_run_sends_nothing(tmp_path):
    folder = files_folder(tmp_path)
    settings = files_settings(tmp_path / "data")
    graph = FakeGraph()
    first = files_run(folder, settings, graph)
    graph.calls.clear()

    second = files_run(folder, settings, graph)

    assert graph.calls == []
    assert second.is_reconciled is True
    assert second.chats == first.chats


def test_a_changed_folder_is_refused_export_changed_with_a_hint_that_names_no_graph(
    tmp_path,
):
    folder = files_folder(tmp_path)
    settings = files_settings(tmp_path / "data")
    files_run(folder, settings, FakeGraph())

    (folder / "read me.txt").write_text("book the seats, edited", encoding="utf-8")

    with pytest.raises(IngestError) as refused:
        files_run(folder, settings, NoGraph())

    assert refused.value.code == "EXPORT_CHANGED"
    assert "graph" not in refused.value.hint


def test_a_folder_read_under_other_settings_is_refused_export_changed(tmp_path):
    folder = files_folder(tmp_path)
    settings = files_settings(tmp_path / "data")
    files_run(folder, settings, FakeGraph())

    with pytest.raises(IngestError) as refused:
        files_run(
            folder, files_settings(tmp_path / "data", files_max_bytes=1024), NoGraph()
        )

    assert refused.value.code == "EXPORT_CHANGED"


def test_a_telegram_run_beside_a_files_run_keeps_two_journals(tmp_path):
    from tests.memory_of_you.ingest.test_runner import two_chats, write_export

    folder = files_folder(tmp_path)
    settings = files_settings(tmp_path / "data")
    graph = FakeGraph()
    telegram_dir = write_export(tmp_path, two_chats())

    files_run(folder, settings, graph)
    asyncio.run(run_ingest(telegram_dir, settings, graph=graph))

    # The media step's cache sits beside the journals; neither run held a
    # medium, so it is the empty file the step makes on first use.
    assert sorted(path.name for path in (tmp_path / "data").iterdir()) == [
        "ingest-files.db",
        "ingest.db",
        "media-cache.db",
    ]


def test_a_dry_files_run_prints_the_account_writes_nothing_and_needs_no_ollama(
    tmp_path, capsys, pre_flight
):
    from memory_of_you.ingest.cli import main

    folder = tmp_path / "the folder"
    folder.mkdir()
    (folder / "notes").mkdir(parents=True)
    (folder / "notes" / "ideas.md").write_text("the train", encoding="utf-8")
    (folder / ".hidden").write_text("text", encoding="utf-8")
    before = everything_under(tmp_path)

    code = main([str(folder), "--dry-run", "--source", "files"])

    assert code == 0
    assert pre_flight.calls == []
    printed = capsys.readouterr().out
    assert "Files: 1 read, 1 not read: hidden 1" in printed
    assert "Dry run:" in printed
    assert everything_under(tmp_path) == before


def test_a_folder_over_the_total_cap_exits_2_and_leaves_no_journal(
    tmp_path, capsys, monkeypatch, pre_flight
):
    from memory_of_you.ingest.cli import main

    folder = tmp_path / "the folder"
    folder.mkdir()
    (folder / "one.txt").write_text("x" * 300, encoding="utf-8")
    (folder / "two.txt").write_text("y" * 300, encoding="utf-8")
    monkeypatch.setenv("MOY_FILES_MAX_TOTAL_BYTES", "500")

    code = main([str(folder), "--source", "files"])

    assert code == 2
    captured = capsys.readouterr()
    assert "The folder holds more text than one run reads" in captured.err
    assert not (tmp_path / "data" / "ingest-files.db").exists()


def test_the_sentinel_reaches_the_graph_and_nothing_else(tmp_path, capsys, caplog):
    import logging

    from tests.memory_of_you.telegram_export import fixtures

    folder = tmp_path / "the folder"
    folder.mkdir()
    (folder / "one.txt").write_text(
        f"{fixtures.TEXT_MARKER} {fixtures.CHAT_MARKER}", encoding="utf-8"
    )
    data = tmp_path / "data"
    graph = FakeGraph()
    caplog.set_level(logging.DEBUG)

    files_run(folder, files_settings(data), graph)

    assert all(
        fixtures.TEXT_MARKER in call.body and fixtures.CHAT_MARKER in call.body
        for call in graph.calls
    )
    output = capsys.readouterr()
    written = [
        (data / name).read_bytes()
        for name in ("ingest-files.db", "ingest-files.db-wal")
        if (data / name).exists()
    ]
    for marker in (fixtures.TEXT_MARKER, fixtures.CHAT_MARKER):
        assert marker not in caplog.text
        assert marker not in output.out
        assert marker not in output.err
        assert all(marker.encode() not in content for content in written)
