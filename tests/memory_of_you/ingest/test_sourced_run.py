"""Tests for a run of a source other than Telegram: read, planned, written and resumed with its source; the command line's `--source`; and the refusals a run meets (SPEC-sources.md, Behaviour 10 and 11)."""

import asyncio
import logging
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from memory_of_you.graph import EpisodeInput
from memory_of_you.ingest import (
    TELEGRAM,
    TELEGRAM_ID,
    ChatProgress,
    IngestError,
    IngestReport,
    IngestSettings,
    run_ingest,
)
from memory_of_you.ingest.cli import main
from memory_of_you.ingest.episodes import plan_chat
from memory_of_you.ingest.journal import (
    FINGERPRINT_KEY,
    LIMITS_KEY,
    SCHEMA,
    SCHEMA_VERSION,
    SOURCE_KEY,
    export_fingerprint,
)
from memory_of_you.telegram_export import load_export
from tests.memory_of_you.fakes.graph import FakeGraph
from tests.memory_of_you.fakes.source import (
    SAMPLE,
    read_sample,
    write_sample,
)
from tests.memory_of_you.ingest.test_cli import (
    CHECKED,
)
from tests.memory_of_you.ingest.test_cli import data_dir_under_tmp_path as cli_data_dir
from tests.memory_of_you.ingest.test_cli import pre_flight as cli_pre_flight
from tests.memory_of_you.ingest.test_runner import (
    ROWS,
    NoGraph,
    everything_under,
    planned_episodes,
    read,
    state_of,
    two_chats,
    uuids,
    write_export,
)

# The command line's own fixtures, under the names its tests ask for them by.
pre_flight = cli_pre_flight
data_dir_under_tmp_path = cli_data_dir

from tests.memory_of_you.telegram_export import fixtures

FIRST = 1709628000  # 2024-03-05T06:40:00Z
SAMPLES_JOURNAL = "ingest-sample.db"
UNKNOWN = [
    "moy-ingest: Unknown source",
    "Hint: The sources this build knows: telegram, files",
]


def stamp(seconds: int) -> str:
    return datetime.fromtimestamp(seconds, UTC).isoformat()


def thread(thread_id: int, name: str | None, lines: list[dict]) -> dict:
    """One thread as the sample's file holds it."""
    return {"id": thread_id, "name": name, "lines": lines}


def burst(count: int, first: int = 1) -> list[dict]:
    """`count` lines a minute apart, so they sit in one run."""
    return [
        {"id": number, "at": stamp(FIRST + number * 60), "text": "short"}
        for number in range(first, first + count)
    ]


def planted(count: int) -> list[dict]:
    """`count` lines a minute apart, each text the content marker."""
    return [
        {"id": number, "at": stamp(FIRST + number * 60), "text": fixtures.TEXT_MARKER}
        for number in range(1, count + 1)
    ]


def spaced_out(count: int) -> list[dict]:
    """`count` planted lines 25 hours apart, so each one is an episode of its own."""
    return [
        {
            "id": number,
            "at": stamp(FIRST + number * 90_000),
            "text": fixtures.TEXT_MARKER,
        }
        for number in range(1, count + 1)
    ]


def two_threads() -> list[dict]:
    """Two threads: 45 planted lines in the first, so three episodes, and 7 in the second, so one."""
    return [
        thread(7, fixtures.CHAT_MARKER, planted(45)),
        thread(-100, "Notes", planted(7)),
    ]


def sample_folder(tmp_path: Path, threads: list[dict], folder: str = "sample") -> Path:
    """A folder holding the sample's file with `threads`."""
    write_sample(tmp_path / folder, {"threads": threads})
    return tmp_path / folder


def settings_in(data_dir: Path, **overrides) -> IngestSettings:
    return IngestSettings(data_dir=data_dir, **overrides)


def dry_run(folder: Path, settings: IngestSettings, graph=None) -> IngestReport:
    return asyncio.run(
        run_ingest(folder, settings, graph=graph, dry_run=True, source=SAMPLE)
    )


def real_run(folder: Path, settings: IngestSettings, graph, **options) -> IngestReport:
    return asyncio.run(
        run_ingest(folder, settings, graph=graph, source=SAMPLE, **options)
    )


def planned(folder: Path, settings: IngestSettings):
    """The episodes a run of the sample plans from `folder`, in thread order."""
    export = read_sample(folder, settings).export
    return [
        plan
        for chat in export.chats
        for plan in plan_chat(chat, export.messages(chat.id), settings, SAMPLE)
    ]


def first_line_only(chat, messages, settings, source=None):
    """`plan_chat` as a broken plan would behave: every line after the first is lost."""
    return plan_chat(chat, messages[:1], settings, source)


def old_journal(journal_file: Path, export_dir: Path, settings: IngestSettings) -> None:
    """A journal as the old build would leave it, by raw SQL: every planned episode of the export done, the export's fingerprint and the limits, and no `source` row."""
    fingerprint = export_fingerprint(export_dir, load_export(export_dir))
    connection = sqlite3.connect(journal_file)
    connection.execute("PRAGMA journal_mode = WAL")
    connection.executescript(SCHEMA)
    connection.executemany(
        "INSERT INTO meta (key, value) VALUES (?, ?)",
        [
            (FINGERPRINT_KEY, fingerprint),
            ("schema_version", SCHEMA_VERSION),
            (LIMITS_KEY, "20:4000:24"),
        ],
    )
    connection.executemany(
        "INSERT INTO episodes (uuid, chat_id, name, start_ordinal, first_id, last_id,"
        " message_count, body_hash, status, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'done', '2026-12-20T00:00:00+00:00')",
        [
            (
                plan.uuid,
                plan.chat_id,
                plan.name,
                plan.start_ordinal,
                plan.first_id,
                plan.last_id,
                plan.message_count,
                plan.body_hash,
            )
            for plan in planned_episodes(export_dir, settings)
        ],
    )
    connection.commit()
    connection.close()


def meta(journal_file: Path) -> dict[str, str]:
    reader = sqlite3.connect(journal_file)
    try:
        return dict(reader.execute("SELECT key, value FROM meta").fetchall())
    finally:
        reader.close()


@pytest.fixture
def sample_known(monkeypatch):
    """The command line knows the synthetic source beside Telegram."""
    monkeypatch.setattr(
        "memory_of_you.ingest.cli.KNOWN", (TELEGRAM, SAMPLE), raising=True
    )


# ---- Abuse: a source this build does not know ----


@pytest.mark.parametrize(
    "typed",
    ["sample", "TELEGRAM", "../x", "", "sample\n"],
    ids=["a-word", "a-capital", "a-path", "empty", "a-line-break"],
)
def test_a_source_this_build_does_not_know_exits_2_without_echoing_it(
    tmp_path, capsys, pre_flight, typed
):
    code = main([str(tmp_path), "--dry-run", "--source", typed])

    assert code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.splitlines() == UNKNOWN
    if typed:
        assert typed not in captured.err
    assert pre_flight.calls == []
    assert not (tmp_path / "data").exists()


# ---- The command line with a source ----


def test_a_dry_run_of_the_sample_prints_its_counts_and_exits_0(
    tmp_path, capsys, pre_flight, sample_known
):
    folder = sample_folder(tmp_path, two_threads())

    code = main([str(folder), "--dry-run", "--source", "sample"])

    assert code == 0
    assert capsys.readouterr().out == (
        "         Chat  Kind                Messages  Episodes  Done  Failed\n"
        "            7  thread                    45         3     0       0\n"
        "         -100  thread                     7         1     0       0\n"
        "Dry run: 52 messages in 4 episodes, nothing written\n"
    )
    assert pre_flight.calls == []
    assert not (tmp_path / "data").exists()


def test_a_real_run_of_the_sample_through_the_command_line_keeps_its_own_journal(
    tmp_path, capsys, pre_flight, sample_known
):
    folder = sample_folder(tmp_path, two_threads())

    code = main([str(folder), "--source", "sample"])

    assert code == 0
    assert capsys.readouterr().out == (
        "         Chat  Kind                Messages  Episodes  Done  Failed\n"
        "            7  thread                    45         3     3       0\n"
        "         -100  thread                     7         1     1       0\n"
        "Reconciled: yes, 52 messages in 4 episodes\n"
    )
    assert pre_flight.calls == ["prepare", CHECKED, "open"]
    assert not (tmp_path / "data" / "ingest.db").exists()
    assert meta(tmp_path / "data" / SAMPLES_JOURNAL)[SOURCE_KEY] == "sample"


def test_a_reader_that_fails_exits_2_with_its_own_words_and_makes_no_data_directory(
    tmp_path, capsys, pre_flight, sample_known
):
    code = main([str(tmp_path / "nowhere"), "--dry-run", "--source", "sample"])

    assert code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "moy-ingest: The folder holds no sample.json\n"
        "Hint: Point at a folder holding sample.json\n"
    )
    assert not (tmp_path / "data").exists()


# ---- The run ----


def test_a_run_of_the_sample_ends_reconciled_with_one_done_row_per_planned_episode(
    tmp_path,
):
    folder = sample_folder(tmp_path, two_threads())
    data = tmp_path / "data"
    settings = settings_in(data)

    report = real_run(folder, settings, FakeGraph())

    assert report.chats == (
        ChatProgress(7, "thread", 45, 3, 3, 0),
        ChatProgress(-100, "thread", 7, 1, 1, 0),
    )
    assert report.is_reconciled is True
    assert (report.episodes_done, report.episodes_failed) == (4, 0)
    assert report.ingested_messages() == 52
    assert read(data / SAMPLES_JOURNAL, ROWS) == sorted(
        [
            (
                plan.uuid,
                plan.chat_id,
                plan.name,
                plan.start_ordinal,
                plan.first_id,
                plan.last_id,
                plan.message_count,
                plan.body_hash,
                "done",
                0,
                None,
            )
            for plan in planned(folder, settings)
        ],
        key=lambda row: row[0],
    )
    assert meta(data / SAMPLES_JOURNAL)[SOURCE_KEY] == "sample"
    assert not (data / "ingest.db").exists()


def test_every_planned_episode_is_sent_in_thread_order_under_its_own_name(tmp_path):
    folder = sample_folder(tmp_path, two_threads())
    settings = settings_in(tmp_path / "data")
    graph = FakeGraph()

    real_run(folder, settings, graph)

    assert graph.calls == [
        EpisodeInput(
            plan.uuid,
            plan.name,
            plan.body,
            plan.source_description,
            plan.reference_time,
        )
        for plan in planned(folder, settings)
    ]
    assert [call.name for call in graph.calls] == [
        "sample:7#0:1-20",
        "sample:7#20:21-40",
        "sample:7#40:41-45",
        "sample:-100#0:1-7",
    ]
    assert {call.source_description for call in graph.calls} == {
        "Sample thread 7",
        "Sample thread -100",
    }


def test_a_plan_that_loses_a_parsed_line_is_refused_before_anything_is_written(
    tmp_path, monkeypatch
):
    data = tmp_path / "data"
    folder = sample_folder(tmp_path, two_threads())
    monkeypatch.setattr("memory_of_you.ingest.runner.plan_chat", first_line_only)

    with pytest.raises(IngestError) as refused:
        real_run(folder, settings_in(data), NoGraph())

    assert refused.value.code == "PLAN_UNRECONCILED"
    assert refused.value.hint == "Chat 7: the plan holds 1 of 45 messages"
    assert not data.exists()


def test_an_interrupted_run_resumes_with_exactly_the_remaining_calls(tmp_path):
    data = tmp_path / "data"
    folder = sample_folder(tmp_path, [thread(7, "Trip plans", spaced_out(10))])
    settings = settings_in(data)
    graph = FakeGraph()
    graph.raise_at = 5

    with pytest.raises(KeyboardInterrupt):
        real_run(folder, settings, graph)

    assert len(graph.calls) == 5
    assert (
        read(
            data / SAMPLES_JOURNAL,
            "SELECT status, attempts, last_error FROM episodes ORDER BY start_ordinal",
        )
        == [("done", 0, None)] * 4 + [("pending", 0, None)] * 6
    )
    fifth = graph.calls[4].uuid
    graph.calls.clear()

    report = real_run(folder, settings, graph)

    assert uuids(graph.calls) == [plan.uuid for plan in planned(folder, settings)[4:]]
    assert graph.calls[0].uuid == fifth
    assert report.is_reconciled is True
    assert report.ingested_messages() == 10


def test_a_second_run_over_the_same_folder_sends_nothing_and_stays_reconciled(tmp_path):
    folder = sample_folder(tmp_path, two_threads())
    settings = settings_in(tmp_path / "data")
    graph = FakeGraph()
    first = real_run(folder, settings, graph)
    graph.calls.clear()

    second = real_run(folder, settings, graph)

    assert graph.calls == []
    assert second == first
    assert second.is_reconciled is True


def test_a_dry_run_of_the_sample_writes_nothing(tmp_path):
    folder = sample_folder(tmp_path, two_threads())
    before = everything_under(tmp_path)

    report = dry_run(folder, settings_in(tmp_path / "data"), NoGraph())

    assert report.was_dry_run is True
    assert report.chats[0].episodes_done == 0
    assert everything_under(tmp_path) == before


# ---- The refusals ----


def test_a_second_run_under_other_limits_is_refused_with_the_sources_hint(tmp_path):
    data = tmp_path / "data"
    folder = sample_folder(tmp_path, two_threads())
    settings = settings_in(data)
    real_run(folder, settings, FakeGraph())
    journal_file = data / SAMPLES_JOURNAL
    written = read(journal_file, ROWS)

    with pytest.raises(IngestError) as refused:
        real_run(folder, settings_in(data, episode_max_messages=10), NoGraph())

    assert refused.value.code == "LIMITS_CHANGED"
    assert refused.value.message == (
        "The journal was written under 20 messages, 4000 characters, 24 hours,"
        " and this run's are 10 messages, 4000 characters, 24 hours"
    )
    assert refused.value.hint == (
        f"Catching up with changed limits comes with incremental-ingest;"
        f" {journal_file} belongs to what was ingested first"
    )
    assert read(journal_file, ROWS) == written


def test_a_journal_of_another_export_of_the_sample_is_refused_with_the_sources_hint(
    tmp_path,
):
    data = tmp_path / "data"
    settings = settings_in(data)
    real_run(
        sample_folder(tmp_path, [thread(7, "Notes", burst(3))], "first"),
        settings,
        FakeGraph(),
    )
    journal_file = data / SAMPLES_JOURNAL

    with pytest.raises(IngestError) as refused:
        real_run(
            sample_folder(tmp_path, [thread(7, "Notes", burst(4))], "second"),
            settings,
            NoGraph(),
        )

    assert refused.value.code == "EXPORT_CHANGED"
    assert refused.value.message == "The journal belongs to another export"
    assert refused.value.hint == (
        f"Catching up with what changed comes with incremental-ingest;"
        f" {journal_file} belongs to what was ingested first"
    )


# ---- Two sources in one data directory ----


def test_a_telegram_run_and_a_sample_run_keep_two_journals_beside_one_graph(tmp_path):
    data = tmp_path / "data"
    settings = settings_in(data)
    graph = FakeGraph()
    telegram_dir = write_export(tmp_path, two_chats())
    sample_dir = sample_folder(tmp_path, two_threads())

    real_run(sample_dir, settings, graph)
    asyncio.run(run_ingest(telegram_dir, settings, graph=graph))

    # The media step's cache sits beside the journals (telegram-media).
    assert sorted(path.name for path in data.iterdir()) == [
        "ingest-sample.db",
        "ingest.db",
        "media-cache.db",
    ]
    assert meta(data / "ingest.db")[SOURCE_KEY] == "telegram"
    assert meta(data / SAMPLES_JOURNAL)[SOURCE_KEY] == "sample"
    assert len(graph.calls) == 8


@pytest.mark.parametrize(
    "first,second",
    [(TELEGRAM_ID, "sample"), ("sample", TELEGRAM_ID)],
    ids=["telegrams-then-the-samples", "the-samples-then-telegrams"],
)
def test_a_run_is_refused_the_other_source_s_journal_before_any_graph_call(
    tmp_path, first, second
):
    journal_file = tmp_path / "mine.db"
    settings = settings_in(tmp_path, journal_path=journal_file)
    telegram_dir = write_export(tmp_path, two_chats())
    sample_dir = sample_folder(tmp_path, two_threads())

    def run(source_id, graph):
        if source_id == TELEGRAM_ID:
            return asyncio.run(run_ingest(telegram_dir, settings, graph=graph))
        return real_run(sample_dir, settings, graph)

    run(first, FakeGraph())
    before = journal_file.read_bytes()

    with pytest.raises(IngestError) as refused:
        run(second, NoGraph())

    assert refused.value.code == "SOURCE_CHANGED"
    assert journal_file.read_bytes() == before


# ---- The adoption of an old journal, through a run ----


def test_a_telegram_run_on_an_old_journal_sends_nothing_it_had_already_sent(tmp_path):
    data = tmp_path / "data"
    settings = settings_in(data)
    export_dir = write_export(tmp_path, two_chats())
    data.mkdir()
    old_journal(data / "ingest.db", export_dir, settings)
    graph = FakeGraph()

    report = asyncio.run(run_ingest(export_dir, settings, graph=graph))

    assert graph.calls == []
    assert report.is_reconciled is True
    assert meta(data / "ingest.db")[SOURCE_KEY] == "telegram"


# ---- Privacy: the sentinel in one place ----


def test_the_marker_reaches_the_graph_and_nowhere_else(tmp_path, capsys, caplog):
    data = tmp_path / "data"
    folder = sample_folder(tmp_path, [thread(7, fixtures.CHAT_MARKER, spaced_out(10))])
    settings = settings_in(data)
    failing = planned(folder, settings)[6]
    graph = FakeGraph()
    graph.failing.add(failing.uuid)
    caplog.set_level(logging.DEBUG)

    report = real_run(folder, settings, graph)

    # The markers were there to leak: each is in what the graph was given.
    assert (report.episodes_done, report.episodes_failed) == (9, 1)
    assert all(fixtures.TEXT_MARKER in call.body for call in graph.calls)
    assert all(fixtures.CHAT_MARKER in call.body for call in graph.calls)
    output = capsys.readouterr()
    written = [
        (data / name).read_bytes()
        for name in (SAMPLES_JOURNAL, SAMPLES_JOURNAL + "-wal")
        if (data / name).exists()
    ]
    for marker in (fixtures.CHAT_MARKER, fixtures.TEXT_MARKER):
        assert marker not in caplog.text
        assert marker not in output.out
        assert marker not in output.err
        assert marker not in repr(report)
        assert all(marker.encode() not in content for content in written)
    assert state_of(data / SAMPLES_JOURNAL, failing.uuid) == [
        ("failed", 1, "GRAPH_WRITE_FAILED")
    ]


def test_no_marker_reaches_the_refusal_of_a_run_under_other_limits(tmp_path):
    data = tmp_path / "data"
    folder = sample_folder(tmp_path, [thread(7, fixtures.CHAT_MARKER, planted(45))])
    settings = settings_in(data)
    graph = FakeGraph()
    real_run(folder, settings, graph)

    with pytest.raises(IngestError) as refused:
        real_run(folder, settings_in(data, episode_max_messages=10), NoGraph())

    for marker in (fixtures.CHAT_MARKER, fixtures.TEXT_MARKER):
        assert marker not in refused.value.message
        assert marker not in refused.value.hint
