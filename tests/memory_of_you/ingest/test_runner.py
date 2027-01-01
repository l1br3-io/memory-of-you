"""Tests for memory_of_you.ingest.runner: one export, parsed, planned and reported; a dry run writes nothing, a real run writes one episode at a time."""

import asyncio
import logging
import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from memory_of_you.graph import EpisodeInput, EpisodeRecord, GraphError
from memory_of_you.ingest import (
    ChatProgress,
    IngestError,
    IngestReport,
    IngestSettings,
    open_journal,
    run_ingest,
)
from memory_of_you.ingest.episodes import EpisodePlan, plan_chat
from memory_of_you.ingest.journal import export_fingerprint
from memory_of_you.telegram_export import ExportError, load_export
from tests.memory_of_you.fakes.graph import FakeGraph
from tests.memory_of_you.telegram_export import fixtures

FIRST = 1709628000  # 2024-03-05T06:40:00Z
# A port nothing listens on, so a run that needed Ollama would fail here.
NO_OLLAMA = "http://127.0.0.1:9"
EPISODE = EpisodeInput(
    uuid="uuid-1",
    name="telegram:123#0:1-1",
    body="the body of one episode",
    source_description="Telegram chat 123",
    reference_time=datetime.fromtimestamp(FIRST, UTC),
)
# Every episode the journal holds, with its state.
ROWS = (
    "SELECT uuid, chat_id, name, start_ordinal, first_id, last_id, message_count,"
    " body_hash, status, attempts, last_error FROM episodes ORDER BY uuid"
)


@pytest.fixture(autouse=True)
def no_moy_variables(monkeypatch):
    """No MOY_* variable leaks in from the shell."""
    for name in list(os.environ):
        if name.startswith("MOY_"):
            monkeypatch.delenv(name)


def settings_in(data_dir: Path, **overrides) -> IngestSettings:
    """The ingest settings for a data directory, with `overrides` on top."""
    return IngestSettings(data_dir=data_dir, **overrides)


def burst(count: int, first: int = 1) -> list:
    """`count` messages a minute apart, so they sit in one run."""
    return [
        fixtures.message(number, str(FIRST + number), "Anna", "user7", text="short")
        for number in range(first, first + count)
    ]


def planted(count: int) -> list:
    """`count` messages a minute apart, the sender's name and the text both markers."""
    return [
        fixtures.message(
            number,
            str(FIRST + number),
            fixtures.SENDER_MARKER,
            "user7",
            text=fixtures.TEXT_MARKER,
        )
        for number in range(1, count + 1)
    ]


def spaced_out(count: int) -> list:
    """`count` planted messages 25 hours apart, so each one is an episode of its own."""
    return [
        fixtures.message(
            number,
            str(FIRST + number * 90_000),
            fixtures.SENDER_MARKER,
            "user7",
            text=fixtures.TEXT_MARKER,
        )
        for number in range(1, count + 1)
    ]


def one_chat(messages: list) -> list:
    """One private supergroup chat, its name the chat marker."""
    return [fixtures.chat(123, fixtures.CHAT_MARKER, "private_supergroup", messages)]


def two_chats() -> list:
    """Two chats: 45 planted messages in the first, so three episodes, and 7 in the second, so one."""
    return [
        fixtures.chat(123, fixtures.CHAT_MARKER, "private_supergroup", planted(45)),
        fixtures.chat(-100, "Notes", "public_channel", planted(7)),
    ]


def write_export(
    tmp_path: Path, chats: list, user_id: int | None = 6013, folder: str = "export"
) -> Path:
    """A synthetic whole-account export under `tmp_path/folder`, with the owner's block unless `user_id` is None."""
    export_dir = tmp_path / folder
    fixtures.write_document(
        export_dir, fixtures.whole_account_export(chats, user_id=user_id)
    )
    return export_dir


def dry_run(export_dir: Path, settings: IngestSettings, graph=None) -> IngestReport:
    """A dry run over an export, awaited to its end."""
    return asyncio.run(run_ingest(export_dir, settings, graph=graph, dry_run=True))


def real_run(
    export_dir: Path, settings: IngestSettings, graph, **options
) -> IngestReport:
    """A real run over an export into `graph`, with `options` for `run_ingest`, awaited to its end."""
    return asyncio.run(run_ingest(export_dir, settings, graph=graph, **options))


def planned_episodes(export_dir: Path, settings: IngestSettings) -> list[EpisodePlan]:
    """The episodes a run of this export plans, in chat order."""
    export = load_export(export_dir)
    return [
        plan
        for chat in export.chats
        for plan in plan_chat(chat, export.messages(chat.id), settings)
    ]


def read(journal_file: Path, sql: str, *parameters: object) -> list[tuple]:
    """What a second connection reads from a journal file."""
    reader = sqlite3.connect(journal_file)
    try:
        return reader.execute(sql, parameters).fetchall()
    finally:
        reader.close()


def state_of(journal_file: Path, uuid: str) -> list[tuple]:
    """The status, attempts and last error of one episode, as a second connection reads it."""
    return read(
        journal_file,
        "SELECT status, attempts, last_error FROM episodes WHERE uuid = ?",
        uuid,
    )


def uuids(calls: list) -> list[str]:
    """The uuids of the episodes a run sent, in order."""
    return [call.uuid for call in calls]


def first_message_only(chat, messages, settings, **_: object) -> list[EpisodePlan]:
    """`plan_chat` as a broken plan would behave: every message after the first is lost."""
    return plan_chat(chat, messages[:1], settings)


def everything_under(folder: Path) -> list[str]:
    """Every path under a folder, so a run can be shown to have added none."""
    return sorted(str(path.relative_to(folder)) for path in folder.rglob("*"))


class NoGraph:
    """Stands where a graph would be passed: any call on it fails the test."""

    def __getattr__(self, name: str) -> None:
        raise AssertionError(f"a run that must not use the graph called {name}")


class WatchedGraph(FakeGraph):
    """The fake with a look at the journal in the middle of every call."""

    def __init__(self, journal_file: Path) -> None:
        super().__init__()
        self._journal_file = journal_file
        self.seen: list[tuple[str, ...]] = []

    async def add_episode(self, episode: EpisodeInput) -> EpisodeRecord:
        self.seen.append(
            tuple(
                status
                for (status,) in read(
                    self._journal_file,
                    "SELECT status FROM episodes ORDER BY start_ordinal",
                )
            )
        )
        return await super().add_episode(episode)


# ---- A dry run ----


def test_a_dry_run_reports_one_chat_progress_per_chat(tmp_path):
    export_dir = write_export(
        tmp_path,
        [
            fixtures.chat(123, fixtures.CHAT_MARKER, "private_supergroup", burst(25)),
            fixtures.chat(-100, "Notes", "public_channel"),
        ],
    )

    report = dry_run(export_dir, settings_in(tmp_path / "data"))

    assert isinstance(report, IngestReport)
    assert report.chats == (
        ChatProgress(123, "private_supergroup", 25, 2, 0, 0),
        ChatProgress(-100, "public_channel", 0, 0, 0, 0),
    )
    assert report.was_dry_run is True
    assert report.owner_known is True
    assert report.storage_form == "none"
    assert (report.episodes_done, report.episodes_failed, report.is_reconciled) == (
        0,
        0,
        False,
    )
    assert report.ingested_messages() == 0


def test_an_export_without_the_owner_s_id_reports_the_owner_as_unknown(tmp_path):
    export_dir = write_export(
        tmp_path, [fixtures.chat(123, None, "private_chat", burst(3))], user_id=None
    )

    report = dry_run(export_dir, settings_in(tmp_path / "data"))

    assert report.owner_known is False


def test_a_dry_run_creates_nothing(tmp_path):
    export_dir = write_export(
        tmp_path,
        [
            fixtures.chat(123, fixtures.CHAT_MARKER, "private_supergroup", burst(25)),
            fixtures.chat(-100, "Notes", "public_channel"),
        ],
    )
    before = everything_under(tmp_path)
    result = export_dir / "result.json"
    stat = result.stat()

    dry_run(export_dir, settings_in(tmp_path / "data"))

    assert everything_under(tmp_path) == before
    assert not (tmp_path / "data").exists()
    assert (result.stat().st_size, result.stat().st_mtime_ns) == (
        stat.st_size,
        stat.st_mtime_ns,
    )


def test_a_dry_run_needs_no_ollama(tmp_path):
    export_dir = write_export(
        tmp_path, [fixtures.chat(123, "Work", "private_supergroup", burst(3))]
    )

    report = dry_run(export_dir, settings_in(tmp_path / "data", ollama_url=NO_OLLAMA))

    assert report.chats == (ChatProgress(123, "private_supergroup", 3, 1, 0, 0),)


def test_a_dry_run_makes_no_call_on_a_graph_it_is_given(tmp_path):
    export_dir = write_export(tmp_path, two_chats())

    report = dry_run(export_dir, settings_in(tmp_path / "data"), graph=NoGraph())

    assert report.was_dry_run is True
    assert not (tmp_path / "data").exists()


@pytest.mark.parametrize(
    ("how", "code"),
    [
        ("a-missing-folder", "EXPORT_NOT_FOUND"),
        ("not-json", "EXPORT_INVALID_JSON"),
        ("no-chat-list", "EXPORT_UNSUPPORTED_LAYOUT"),
    ],
)
def test_an_unreadable_export_raises_the_parser_s_export_error_unchanged(
    tmp_path, how, code
):
    export_dir = tmp_path / "export"
    if how == "not-json":
        fixtures.write_text(export_dir, "{not json")
    elif how == "no-chat-list":
        fixtures.write_document(export_dir, {"personal_information": {"user_id": 6013}})

    with pytest.raises(ExportError) as raised:
        dry_run(export_dir, settings_in(tmp_path / "data"))

    assert type(raised.value) is ExportError
    assert raised.value.code == code
    assert not (tmp_path / "data").exists()


# ---- A real run ----


def test_a_full_run_ends_reconciled_with_one_done_row_per_planned_episode(tmp_path):
    export_dir = write_export(tmp_path, two_chats())
    data = tmp_path / "data"
    settings = settings_in(data)

    report = real_run(export_dir, settings, FakeGraph())

    assert report.chats == (
        ChatProgress(123, "private_supergroup", 45, 3, 3, 0),
        ChatProgress(-100, "public_channel", 7, 1, 1, 0),
    )
    assert report.was_dry_run is False
    assert report.is_reconciled is True
    assert report.ingested_messages() == 52
    assert (report.episodes_done, report.episodes_failed) == (4, 0)
    assert report.storage_form == "file"
    assert read(data / "ingest.db", ROWS) == sorted(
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
            for plan in planned_episodes(export_dir, settings)
        ],
        key=lambda row: row[0],
    )


def test_every_planned_episode_is_sent_as_planned_in_chat_order(tmp_path):
    export_dir = write_export(tmp_path, two_chats())
    settings = settings_in(tmp_path / "data")
    graph = FakeGraph()

    real_run(export_dir, settings, graph)

    assert graph.calls == [
        EpisodeInput(
            plan.uuid,
            plan.name,
            plan.body,
            plan.source_description,
            plan.reference_time,
        )
        for plan in planned_episodes(export_dir, settings)
    ]


def test_episodes_go_one_at_a_time_and_each_is_marked_done_only_after_the_graph_returns(
    tmp_path,
):
    data = tmp_path / "data"
    export_dir = write_export(
        tmp_path,
        [fixtures.chat(123, fixtures.CHAT_MARKER, "private_supergroup", planted(45))],
    )
    graph = WatchedGraph(data / "ingest.db")

    report = real_run(export_dir, settings_in(data), graph)

    assert graph.seen == [
        ("pending", "pending", "pending"),
        ("done", "pending", "pending"),
        ("done", "done", "pending"),
    ]
    assert report.is_reconciled is True


def test_a_plan_that_loses_a_parsed_message_is_refused_before_anything_is_written(
    tmp_path, monkeypatch
):
    data = tmp_path / "data"
    export_dir = write_export(tmp_path, two_chats())
    monkeypatch.setattr("memory_of_you.ingest.runner.plan_chat", first_message_only)

    with pytest.raises(IngestError) as refused:
        real_run(export_dir, settings_in(data), NoGraph())

    assert refused.value.code == "PLAN_UNRECONCILED"
    assert refused.value.hint == "Chat 123: the plan holds 1 of 45 messages"
    # Nothing is written: no journal. (The media step's cache may exist under
    # the data directory, since the step runs before any plan and what it read
    # stays in the cache; this export holds no medium, so nothing is there.)
    assert not (data / "ingest.db").exists()
    assert not (data / "graph.rl").exists()


def test_a_journal_of_another_export_is_refused_before_any_graph_call(tmp_path):
    data = tmp_path / "data"
    settings = settings_in(data)
    other_dir = write_export(
        tmp_path,
        [fixtures.chat(321, "Elsewhere", "private_chat", burst(3))],
        folder="other",
    )
    with open_journal(settings, export_fingerprint(other_dir, load_export(other_dir))):
        pass

    with pytest.raises(IngestError) as refused:
        real_run(write_export(tmp_path, two_chats()), settings, NoGraph())

    assert refused.value.code == "EXPORT_CHANGED"
    assert str(settings.journal_file) in refused.value.hint
    assert str(settings.graph_file) in refused.value.hint


def test_a_real_run_without_a_graph_is_refused_before_anything_is_written(tmp_path):
    data = tmp_path / "data"
    export_dir = write_export(tmp_path, two_chats())

    with pytest.raises(ValueError, match="open graph"):
        asyncio.run(run_ingest(export_dir, settings_in(data)))

    assert not data.exists()


def test_a_real_run_reports_the_storage_form_the_graph_reports(tmp_path):
    export_dir = write_export(tmp_path, two_chats())
    graph = FakeGraph()
    graph.storage_form = "directory"

    report = real_run(export_dir, settings_in(tmp_path / "data"), graph)

    assert report.storage_form == "directory"


# ---- The episode limits ----


def test_a_run_under_other_episode_limits_is_refused_before_any_graph_call(
    tmp_path,
):
    data = tmp_path / "data"
    export_dir = write_export(tmp_path, one_chat(planted(45)))
    graph = FakeGraph()
    real_run(export_dir, settings_in(data), graph)
    journal_file = data / "ingest.db"
    written = read(journal_file, ROWS)

    with pytest.raises(IngestError) as refused:
        real_run(export_dir, settings_in(data, episode_max_messages=10), NoGraph())

    assert refused.value.code == "LIMITS_CHANGED"
    assert str(journal_file) in refused.value.hint
    assert str(data / "graph.rl") in refused.value.hint
    assert read(journal_file, ROWS) == written


def test_after_a_refused_run_the_journal_s_own_limits_pick_up_where_it_stopped(
    tmp_path,
):
    data = tmp_path / "data"
    export_dir = write_export(tmp_path, one_chat(planted(45)))
    settings = settings_in(data)
    graph = FakeGraph()
    first = real_run(export_dir, settings, graph)
    with pytest.raises(IngestError) as refused:
        real_run(export_dir, settings_in(data, episode_max_messages=10), NoGraph())
    assert refused.value.code == "LIMITS_CHANGED"
    graph.calls.clear()

    third = real_run(export_dir, settings, graph)

    assert graph.calls == []
    assert third == first
    assert third.is_reconciled is True


# ---- Resuming, failing and trying again ----

FAILED = "GRAPH_WRITE_FAILED"


def test_an_interrupted_run_resumes_with_exactly_the_remaining_calls(tmp_path):
    data = tmp_path / "data"
    export_dir = write_export(tmp_path, one_chat(spaced_out(10)))
    settings = settings_in(data)
    graph = FakeGraph()
    graph.raise_at = 5

    with pytest.raises(KeyboardInterrupt):
        real_run(export_dir, settings, graph)

    # The interrupt loses the episode in flight alone: it stays pending, as do the five after it.
    assert len(graph.calls) == 5
    assert (
        read(
            data / "ingest.db",
            "SELECT status, attempts, last_error FROM episodes ORDER BY start_ordinal",
        )
        == [("done", 0, None)] * 4 + [("pending", 0, None)] * 6
    )
    fifth = graph.calls[4].uuid
    graph.calls.clear()

    report = real_run(export_dir, settings, graph)

    assert uuids(graph.calls) == [
        plan.uuid for plan in planned_episodes(export_dir, settings)[4:]
    ]
    assert graph.calls[0].uuid == fifth
    assert report.is_reconciled is True
    assert report.ingested_messages() == 10


def test_a_failing_episode_is_marked_failed_with_its_attempt_and_code_and_the_run_goes_on(
    tmp_path,
):
    data = tmp_path / "data"
    export_dir = write_export(tmp_path, one_chat(spaced_out(10)))
    settings = settings_in(data)
    planned = planned_episodes(export_dir, settings)
    failing = planned[6]
    graph = FakeGraph()
    graph.failing.add(failing.uuid)

    report = real_run(export_dir, settings, graph)

    assert uuids(graph.calls) == [plan.uuid for plan in planned]
    assert state_of(data / "ingest.db", failing.uuid) == [("failed", 1, FAILED)]
    assert report.chats == (ChatProgress(123, "private_supergroup", 10, 10, 9, 1),)
    assert (report.episodes_done, report.episodes_failed) == (9, 1)
    assert report.ingested_messages() == 9
    assert report.is_reconciled is False


def test_the_next_run_retries_only_the_failed_episode(tmp_path):
    data = tmp_path / "data"
    export_dir = write_export(tmp_path, one_chat(spaced_out(10)))
    settings = settings_in(data)
    failing = planned_episodes(export_dir, settings)[6]
    graph = FakeGraph()
    graph.failing.add(failing.uuid)
    real_run(export_dir, settings, graph)
    graph.failing.clear()
    graph.calls.clear()

    report = real_run(export_dir, settings, graph)

    assert uuids(graph.calls) == [failing.uuid]
    assert state_of(data / "ingest.db", failing.uuid) == [("done", 1, None)]
    assert report.is_reconciled is True


def test_a_failed_episode_is_left_alone_once_it_is_out_of_attempts(tmp_path):
    data = tmp_path / "data"
    export_dir = write_export(tmp_path, one_chat(spaced_out(10)))
    settings = settings_in(data)  # three attempts at most, the default
    planned = planned_episodes(export_dir, settings)
    failing = planned[6]
    graph = FakeGraph()
    graph.failing.add(failing.uuid)
    # Every run is one attempt more, and from the second on only the failed episode is sent.
    for attempt, sent in enumerate((planned, [failing], [failing]), start=1):
        graph.calls.clear()

        real_run(export_dir, settings, graph)

        assert uuids(graph.calls) == [plan.uuid for plan in sent]
        assert state_of(data / "ingest.db", failing.uuid) == [
            ("failed", attempt, FAILED)
        ]
    graph.calls.clear()

    report = real_run(export_dir, settings, graph)

    assert graph.calls == []
    assert state_of(data / "ingest.db", failing.uuid) == [("failed", 3, FAILED)]
    assert (report.episodes_done, report.episodes_failed, report.is_reconciled) == (
        9,
        1,
        False,
    )


def test_retry_failed_resets_the_count_and_sends_the_episode_again(tmp_path):
    data = tmp_path / "data"
    export_dir = write_export(tmp_path, one_chat(spaced_out(10)))
    settings = settings_in(data)
    failing = planned_episodes(export_dir, settings)[6]
    graph = FakeGraph()
    graph.failing.add(failing.uuid)
    for _ in range(3):
        real_run(export_dir, settings, graph)
    graph.failing.clear()
    graph.calls.clear()

    report = real_run(export_dir, settings, graph, retry_failed=True)

    assert uuids(graph.calls) == [failing.uuid]
    assert state_of(data / "ingest.db", failing.uuid) == [("done", 0, None)]
    assert report.is_reconciled is True


def test_a_second_run_over_the_same_export_makes_no_graph_call_and_stays_reconciled(
    tmp_path,
):
    export_dir = write_export(tmp_path, two_chats())
    settings = settings_in(tmp_path / "data")
    graph = FakeGraph()
    first = real_run(export_dir, settings, graph)
    graph.calls.clear()

    second = real_run(export_dir, settings, graph)

    assert graph.calls == []
    assert second == first
    assert second.is_reconciled is True


# ---- The fake graph ----


def test_the_fake_fails_an_episode_on_demand_and_keeps_the_call():
    graph = FakeGraph()
    graph.failing.add(EPISODE.uuid)

    with pytest.raises(GraphError) as failed:
        asyncio.run(graph.add_episode(EPISODE))

    assert failed.value.code == "GRAPH_WRITE_FAILED"
    assert graph.calls == [EPISODE]


def test_the_fake_raises_on_one_call_on_demand():
    graph = FakeGraph()
    graph.raise_at = 2

    asyncio.run(graph.add_episode(EPISODE))
    with pytest.raises(KeyboardInterrupt):
        asyncio.run(graph.add_episode(EPISODE))
    asyncio.run(graph.add_episode(EPISODE))

    assert graph.calls == [EPISODE, EPISODE, EPISODE]


# ---- Privacy ----


def test_no_log_record_or_output_line_carries_a_marker_after_a_run(
    tmp_path, capsys, caplog
):
    export_dir = write_export(tmp_path, one_chat(spaced_out(10)))
    settings = settings_in(tmp_path / "data")
    graph = FakeGraph()
    graph.failing.add(planned_episodes(export_dir, settings)[6].uuid)
    caplog.set_level(logging.DEBUG)

    report = real_run(export_dir, settings, graph)

    # The markers were there to leak: each is in what the graph was given.
    assert (report.episodes_done, report.episodes_failed) == (9, 1)
    assert all(
        marker in call.body for call in graph.calls for marker in fixtures.MARKERS
    )
    output = capsys.readouterr()
    for marker in fixtures.MARKERS:
        assert marker not in caplog.text
        assert marker not in output.out
        assert marker not in output.err


def test_no_marker_reaches_the_refusal_of_a_run_under_other_episode_limits(tmp_path):
    export_dir = write_export(tmp_path, one_chat(planted(45)))
    data = tmp_path / "data"
    graph = FakeGraph()
    real_run(export_dir, settings_in(data), graph)

    # The markers were there to leak: each is in what the graph was given.
    assert all(
        marker in call.body for call in graph.calls for marker in fixtures.MARKERS
    )
    with pytest.raises(IngestError) as refused:
        real_run(export_dir, settings_in(data, episode_max_messages=10), NoGraph())

    for marker in fixtures.MARKERS:
        assert marker not in refused.value.message
        assert marker not in refused.value.hint
