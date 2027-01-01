"""Tests for a catch-up through `run_ingest`: the refusals, the plan made from the coverage, the report's new fields, and the dry run, on the fake graph and the fixtures (SPEC-incremental-ingest.md, Testing strategy)."""

import asyncio
import re
import sqlite3
from collections import Counter
from pathlib import Path

import pytest

from memory_of_you.ingest import ChatProgress, IngestError, IngestSettings, run_ingest
from tests.memory_of_you.fakes.graph import FakeGraph
from tests.memory_of_you.fakes.source import SAMPLE, write_sample
from tests.memory_of_you.ingest.test_cli import data_dir_under_tmp_path as cli_data_dir
from tests.memory_of_you.ingest.test_cli import pre_flight as cli_pre_flight
from tests.memory_of_you.ingest.test_runner import (
    NoGraph,
    burst,
    planned_episodes,
    read,
    spaced_out,
    two_chats,
    write_export,
)
from tests.memory_of_you.telegram_export import fixtures

# The command line's own fixtures, under the names its tests ask for them by.
pre_flight = cli_pre_flight
data_dir_under_tmp_path = cli_data_dir

LINE = re.compile(r"\[c=(-?\d+) m=(-?\d+)")
NO_TIME = {"id": 9, "type": "unsupported"}


def settings_in(data_dir: Path, **overrides) -> IngestSettings:
    return IngestSettings(data_dir=data_dir, **overrides)


def chat_of(chat_id: int, messages: list) -> list:
    """One chat as the exporter writes it: a supergroup for a positive id, a channel for a negative one."""
    return [
        {
            "name": "Notes",
            "type": "private_supergroup" if chat_id > 0 else "public_channel",
            "id": chat_id,
            "messages": messages,
        }
    ]


def run(export_dir: Path, settings: IngestSettings, graph, **options):
    """A run over `export_dir`, awaited to its end."""
    return asyncio.run(run_ingest(export_dir, settings, graph=graph, **options))


def sent(graph: FakeGraph) -> Counter:
    """Every `(chat id, message id)` the graph was given, as its episodes' lines hold them, counted."""
    counts: Counter = Counter()
    for call in graph.calls:
        for line in call.body.split("\n")[1:]:
            found = LINE.match(line)
            if found is not None:
                counts[(int(found[1]), int(found[2]))] += 1
    return counts


def export_holds(export_dir: Path) -> Counter:
    """Every `(chat id, message id)` the export at `export_dir` holds, counted."""
    from memory_of_you.telegram_export import load_export

    export = load_export(export_dir)
    counts: Counter = Counter()
    for chat in export.chats:
        for message in export.messages(chat.id):
            counts[(chat.id, message.id)] += 1
    return counts


def done_ids(journal_file: Path) -> list[str]:
    """The uuids of the journal's done episodes, as a second connection reads them."""
    return [
        uuid
        for (uuid,) in read(
            journal_file, "SELECT uuid FROM episodes WHERE status = 'done'"
        )
    ]


def row_uuids(journal_file: Path) -> list[str]:
    """Every uuid the journal's episodes table holds."""
    return [uuid for (uuid,) in read(journal_file, "SELECT uuid FROM episodes")]


def meta(journal_file: Path) -> dict[str, str]:
    """The journal's `meta` rows, as a second connection reads them."""
    reader = sqlite3.connect(journal_file)
    try:
        return dict(reader.execute("SELECT key, value FROM meta").fetchall())
    finally:
        reader.close()


def by_hand(journal_file: Path) -> sqlite3.Connection:
    """A second connection that writes, as an owner's own act on the file."""
    return sqlite3.connect(journal_file, isolation_level=None)


# ---- A plain run is as today, with the export counted ----


def test_a_plain_run_s_report_is_today_s_with_the_export_counted(tmp_path):
    export_dir = write_export(tmp_path, two_chats())
    graph = FakeGraph()

    report = run(export_dir, settings_in(tmp_path / "data"), graph)

    assert report.export_messages == 52
    assert report.was_catch_up is False
    assert report.already_ingested == 0
    assert report.no_longer_in_export == 0
    assert report.is_reconciled is True
    assert report.ingested_messages() == 52


# ---- A first run, then a catch-up ----


def test_a_catch_up_sends_every_message_of_the_newer_export_as_often_as_it_holds_it(
    tmp_path,
):
    export_dir = write_export(
        tmp_path, chat_of(123, burst(10)) + chat_of(-100, burst(7))
    )
    graph = FakeGraph()
    settings = settings_in(tmp_path / "data")
    run(export_dir, settings, graph)
    first = len(graph.calls)
    write_export(
        tmp_path,
        chat_of(123, burst(12)) + chat_of(-100, burst(7) + burst(1, first=99)),
    )

    report = run(export_dir, settings, graph, catch_up=True)

    assert report.was_catch_up is True
    assert report.already_ingested == 17
    assert report.no_longer_in_export == 0
    assert report.export_messages == 20
    assert report.is_reconciled is True
    assert report.ingested_messages() == 20
    # Every (chat, id) of the newer export was sent exactly as often as it holds it.
    held = export_holds(export_dir)
    counted = sent(graph)
    for pair, number in held.items():
        assert counted[pair] == number
    # And the catch-up's own sends are the two new episodes alone.
    assert len(graph.calls) - first == 2


def test_a_chat_that_repeats_an_id_leaves_one_occurrence_to_add(tmp_path):
    export_dir = write_export(tmp_path, chat_of(123, burst(1, first=5)))
    graph = FakeGraph()
    settings = settings_in(tmp_path / "data")
    run(export_dir, settings, graph)
    write_export(tmp_path, chat_of(123, burst(2, first=5)))

    report = run(export_dir, settings, graph, catch_up=True)

    assert report.is_reconciled is True
    held = export_holds(export_dir)
    counted = sent(graph)
    for pair, number in held.items():
        assert counted[pair] == number


def test_an_old_entry_without_a_time_is_sent_never_again_and_the_new_timed_ones_form_a_stretch(
    tmp_path,
):
    export_dir = write_export(tmp_path, chat_of(123, burst(1) + [NO_TIME]))
    graph = FakeGraph()
    settings = settings_in(tmp_path / "data")
    run(export_dir, settings, graph)
    write_export(tmp_path, chat_of(123, burst(3) + [NO_TIME]))

    report = run(export_dir, settings, graph, catch_up=True)

    assert report.is_reconciled is True
    new_sends = sent(graph) - Counter({(123, 1): 1, (123, 9): 1})
    assert new_sends == Counter({(123, 2): 1, (123, 3): 1})


def test_a_chat_the_first_export_lacked_is_all_new(tmp_path):
    export_dir = write_export(tmp_path, chat_of(123, burst(3)))
    graph = FakeGraph()
    settings = settings_in(tmp_path / "data")
    run(export_dir, settings, graph)
    write_export(tmp_path, chat_of(123, burst(3)) + chat_of(-100, burst(5)))

    report = run(export_dir, settings, graph, catch_up=True)

    assert report.already_ingested == 3
    assert report.export_messages == 8
    assert report.is_reconciled is True
    assert ChatProgress(-100, "public_channel", 5, 1, 1, 0) in report.chats


# ---- A message the newer export lacks ----


def test_a_deleted_message_is_counted_and_left_in_the_graph(tmp_path):
    export_dir = write_export(tmp_path, chat_of(123, burst(10)))
    graph = FakeGraph()
    settings = settings_in(tmp_path / "data")
    run(export_dir, settings, graph)
    held = len(graph.calls)
    write_export(tmp_path, chat_of(123, burst(9)))

    report = run(export_dir, settings, graph, catch_up=True)

    assert report.no_longer_in_export == 1
    assert report.already_ingested == 9
    assert report.export_messages == 9
    assert report.is_reconciled is True
    assert report.ingested_messages() == 9
    # Nothing was removed from the graph, and nothing new was sent.
    assert len(graph.calls) == held


def test_the_older_export_again_adds_what_it_holds_and_a_plain_run_is_refused(tmp_path):
    # The newer export is the one in the graph: message 10 was deleted since.
    export_dir = write_export(tmp_path, chat_of(123, burst(9)))
    graph = FakeGraph()
    settings = settings_in(tmp_path / "data")
    run(export_dir, settings, graph)
    write_export(tmp_path, chat_of(123, burst(10)))

    with pytest.raises(IngestError) as refused:
        run(export_dir, settings, graph)

    assert refused.value.code == "EXPORT_CHANGED"
    assert refused.value.hint.endswith(
        "or run again with --catch-up to add what this export holds that is new"
    )

    report = run(export_dir, settings, graph, catch_up=True)

    assert report.is_reconciled is True
    assert report.ingested_messages() == 10
    assert sent(graph)[(123, 10)] == 1


# ---- Stopped half way, failed, resumed ----


def test_a_run_stopped_half_way_resumes_with_exactly_the_rest(tmp_path):
    export_dir = write_export(tmp_path, chat_of(123, spaced_out(3)))
    graph = FakeGraph()
    settings = settings_in(tmp_path / "data")
    run(export_dir, settings, graph)
    write_export(tmp_path, chat_of(123, spaced_out(6)))
    graph.raise_at = 5  # the second of the three new episodes

    with pytest.raises(KeyboardInterrupt):
        run(export_dir, settings, graph, catch_up=True)

    journal_file = tmp_path / "data" / "ingest.db"
    assert len(done_ids(journal_file)) == 4
    graph.raise_at = None
    sent_before = len(graph.calls)

    report = run(export_dir, settings, graph, catch_up=True)

    assert report.is_reconciled is True
    assert len(graph.calls) - sent_before == 2

    sent_before = len(graph.calls)
    run(export_dir, settings, graph, catch_up=True)
    assert len(graph.calls) == sent_before


def test_a_failed_episode_under_the_limit_is_sent_again_and_retry_failed_after_the_limit(
    tmp_path,
):
    export_dir = write_export(tmp_path, chat_of(123, spaced_out(3)))
    graph = FakeGraph()
    settings = settings_in(tmp_path / "data")
    run(export_dir, settings, graph)
    write_export(tmp_path, chat_of(123, spaced_out(6)))
    failing = planned_episodes(export_dir, IngestSettings())[-1].uuid
    graph.failing = {failing}
    run(export_dir, settings, graph, catch_up=True)  # attempts: 1
    run(export_dir, settings, graph, catch_up=True)  # under the limit: sent again
    sent_before = len(graph.calls)
    run(export_dir, settings, graph, catch_up=True)  # and again: attempts: 3
    assert len(graph.calls) - sent_before == 1

    # Out of attempts, the run sends nothing.
    sent_before = len(graph.calls)
    report = run(export_dir, settings, graph, catch_up=True)
    assert len(graph.calls) == sent_before
    assert report.is_reconciled is False

    # With --retry-failed the attempt counts are reset and it alone is sent again.
    graph.failing = set()
    report = run(export_dir, settings, graph, catch_up=True, retry_failed=True)
    assert len(graph.calls) - sent_before == 1
    assert report.is_reconciled is True


# ---- The refusals ----


def test_a_source_that_cannot_be_caught_up_is_refused_and_no_journal_is_made(tmp_path):
    folder = write_sample(tmp_path / "sample").parent
    graph = FakeGraph()

    with pytest.raises(IngestError) as refused:
        run(folder, settings_in(tmp_path / "data"), graph, source=SAMPLE, catch_up=True)

    assert refused.value.code == "CATCH_UP_UNSUPPORTED"
    assert refused.value.message == "The Sample source cannot be caught up"
    assert refused.value.hint == "--catch-up works for Telegram alone today"
    assert graph.calls == []
    assert not (tmp_path / "data" / "ingest-sample.db").exists()
    assert not (tmp_path / "data" / "ingest.db").exists()


def test_an_export_that_says_no_account_is_refused_before_the_journal_is_opened(
    tmp_path,
):
    export_dir = write_export(tmp_path, chat_of(123, burst(3)))
    fixtures.write_document(
        export_dir,
        fixtures.whole_account_export(
            [
                {
                    "name": "Notes",
                    "type": "private_supergroup",
                    "id": 123,
                    "messages": burst(3),
                }
            ]
        ),
    )
    graph = FakeGraph()

    with pytest.raises(IngestError) as refused:
        run(export_dir, settings_in(tmp_path / "data"), graph, catch_up=True)

    assert refused.value.code == "INSTANCE_CHANGED"
    assert refused.value.message == "This export does not say which account made it"
    assert graph.calls == []
    assert not (tmp_path / "data").exists()


def test_a_journal_of_another_account_is_refused_before_its_ids_are_looked_at(tmp_path):
    export_dir = write_export(tmp_path, chat_of(123, burst(3)))
    graph = FakeGraph()
    settings = settings_in(tmp_path / "data")
    run(export_dir, settings, graph)
    journal_file = tmp_path / "data" / "ingest.db"
    writer = by_hand(journal_file)
    try:
        writer.execute("UPDATE episodes SET message_ids = NULL")
        # Another account's row, so the account check fires before the ids are read.
        writer.execute(
            "UPDATE meta SET value = 'user999' WHERE key = 'source_instance'"
        )
    finally:
        writer.close()

    with pytest.raises(IngestError) as refused:
        run(export_dir, settings, graph, catch_up=True)

    assert refused.value.code == "INSTANCE_CHANGED"
    assert refused.value.message == "The journal belongs to another account"


def test_a_done_row_without_ids_refuses_the_catch_up_and_sends_nothing(tmp_path):
    export_dir = write_export(tmp_path, chat_of(123, burst(3)))
    graph = FakeGraph()
    settings = settings_in(tmp_path / "data")
    run(export_dir, settings, graph)
    sent_before = len(graph.calls)
    journal_file = tmp_path / "data" / "ingest.db"
    writer = by_hand(journal_file)
    try:
        writer.execute("UPDATE episodes SET message_ids = NULL")
    finally:
        writer.close()
    rows_before = read(journal_file, "SELECT * FROM episodes")

    with pytest.raises(IngestError) as refused:
        run(export_dir, settings, graph, catch_up=True)

    assert refused.value.code == "CATCH_UP_UNSUPPORTED"
    assert len(graph.calls) == sent_before
    assert read(journal_file, "SELECT * FROM episodes") == rows_before


# ---- The journal of a catch-up ----


def test_the_fingerprint_moves_and_the_undone_rows_are_forgotten(tmp_path):
    export_dir = write_export(tmp_path, chat_of(123, spaced_out(3)))
    graph = FakeGraph()
    settings = settings_in(tmp_path / "data")
    graph.raise_at = 2
    with pytest.raises(KeyboardInterrupt):
        run(export_dir, settings, graph)
    graph.raise_at = None
    journal_file = tmp_path / "data" / "ingest.db"
    assert len(row_uuids(journal_file)) == 3

    write_export(tmp_path, chat_of(123, spaced_out(6)))
    run(export_dir, settings, graph, catch_up=True)

    assert meta(journal_file)["source_instance"] == "user6013"
    assert len(done_ids(journal_file)) == 6
    assert len(row_uuids(journal_file)) == 6


def test_the_instance_row_is_written_by_a_plain_run_and_kept_by_a_catch_up(tmp_path):
    export_dir = write_export(tmp_path, chat_of(123, burst(3)))
    graph = FakeGraph()
    settings = settings_in(tmp_path / "data")
    run(export_dir, settings, graph)
    journal_file = tmp_path / "data" / "ingest.db"
    assert meta(journal_file)["source_instance"] == "user6013"

    run(export_dir, settings, graph, catch_up=True)

    assert meta(journal_file)["source_instance"] == "user6013"


# ---- The report and the dry run ----


def test_the_report_counts_old_and_new_episodes_and_this_run_s_failures(tmp_path):
    export_dir = write_export(tmp_path, chat_of(123, spaced_out(3)))
    graph = FakeGraph()
    settings = settings_in(tmp_path / "data")
    run(export_dir, settings, graph)
    write_export(tmp_path, chat_of(123, spaced_out(6)))
    graph.failing = {planned_episodes(export_dir, IngestSettings())[-1].uuid}

    report = run(export_dir, settings, graph, catch_up=True)

    assert report.episodes_done == 5  # the three old ones and two new ones
    assert report.episodes_failed == 1
    assert report.already_ingested == 3
    assert report.no_longer_in_export == 0
    assert report.export_messages == 6
    assert report.is_reconciled is False
    assert report.ingested_messages() == 5


def test_a_dry_catch_up_reads_the_journal_changes_no_row_and_opens_no_graph(tmp_path):
    export_dir = write_export(tmp_path, chat_of(123, burst(10)))
    settings = settings_in(tmp_path / "data")
    run(export_dir, settings, FakeGraph())
    journal_file = tmp_path / "data" / "ingest.db"
    rows_before = read(journal_file, "SELECT * FROM episodes")
    meta_before = meta(journal_file)
    write_export(tmp_path, chat_of(123, burst(12)))

    report = run(export_dir, settings, NoGraph(), dry_run=True, catch_up=True)

    assert report.was_dry_run is True
    assert report.was_catch_up is True
    assert report.already_ingested == 10
    assert report.export_messages == 12
    assert report.chats == (ChatProgress(123, "private_supergroup", 2, 1, 0, 0),)
    assert read(journal_file, "SELECT * FROM episodes") == rows_before
    assert meta(journal_file) == meta_before


def test_a_dry_catch_up_with_no_journal_finds_every_message_new(tmp_path):
    export_dir = write_export(tmp_path, chat_of(123, burst(3)))

    report = run(
        export_dir,
        settings_in(tmp_path / "data"),
        NoGraph(),
        dry_run=True,
        catch_up=True,
    )

    assert report.was_catch_up is True
    assert report.already_ingested == 0
    assert report.export_messages == 3
    assert report.chats == (ChatProgress(123, "private_supergroup", 3, 1, 0, 0),)
    assert not (tmp_path / "data").exists()


def test_nothing_but_episodes_and_health_reach_the_graph(tmp_path):
    export_dir = write_export(tmp_path, chat_of(123, burst(3)))
    graph = FakeGraph()
    settings = settings_in(tmp_path / "data")
    run(export_dir, settings, graph)
    write_export(tmp_path, chat_of(123, burst(5)))

    run(export_dir, settings, graph, catch_up=True)

    assert graph.searches == []
    assert graph.reads == []
    assert graph.completions == []
