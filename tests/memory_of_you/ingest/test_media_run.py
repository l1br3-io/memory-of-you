"""The step in the run (SPEC-telegram-media.md, Task 11): the fingerprint taken before the documents, the account in the report, a source with no step, and the step before the journal is opened.

Every test runs against a made export of a few entries and one voice note of
a few bytes; the engine is a fake; the graph is the fake graph. No model is
called and no child is started.
"""

import asyncio
import sqlite3
import uuid
from os import environ
from pathlib import Path

import pytest

from memory_of_you.ingest import IngestError, IngestSettings, Source, run_ingest
from memory_of_you.ingest.episodes import EPISODE_NAMESPACE
from memory_of_you.ingest.journal import export_fingerprint
from memory_of_you.ingest.sources import (
    TELEGRAM_ID,
    TELEGRAM_TITLE,
    read_export,
    reading_fingerprint,
    telegram_instance,
)
from memory_of_you.media.reader import MediaReader
from memory_of_you.telegram_export import load_export
from tests.memory_of_you.fakes.graph import FakeGraph
from tests.memory_of_you.fakes.media import FakeVoiceReader
from tests.memory_of_you.telegram_export import fixtures

FIRST = 1709628000
OGG = b"OggS" + b"\x00" * 12


@pytest.fixture(autouse=True)
def no_moy_variables(monkeypatch):
    """No MOY_* variable leaks in from the shell."""
    for name in list(environ):
        if name.startswith("MOY_"):
            monkeypatch.delenv(name)


def settings_in(data_dir: Path) -> IngestSettings:
    """Settings whose speech is READY: three model files, so a real run reads."""
    for name in ("encoder.onnx", "decoder.onnx", "tokens.txt"):
        (data_dir.parent / name).write_bytes(b"model")
    return IngestSettings(
        data_dir=data_dir,
        speech_encoder=data_dir.parent / "encoder.onnx",
        speech_decoder=data_dir.parent / "decoder.onnx",
        speech_tokens=data_dir.parent / "tokens.txt",
    )


def media_source(fake_voice) -> Source:
    """The Telegram source, with its media step standing on the fake engine."""
    return Source(
        TELEGRAM_ID,
        "Telegram",
        TELEGRAM_TITLE,
        read_export,
        reading_fingerprint,
        instance=telegram_instance,
        media=MediaReader(voice=lambda settings: fake_voice),
    )


def plain_source() -> Source:
    """The Telegram source without a step, as a source of no media is."""
    return Source(
        TELEGRAM_ID,
        "Telegram",
        TELEGRAM_TITLE,
        read_export,
        reading_fingerprint,
        instance=telegram_instance,
    )


def write_voice_export(export_dir: Path) -> Path:
    """An export of one chat whose second message carries a voice note; its chat id is not the plain export's, so the note is not in that journal."""
    chat = fixtures.chat(
        456,
        fixtures.CHAT_MARKER,
        "private_supergroup",
        [
            fixtures.message(1, str(FIRST), "Anna", "user7", text="plain"),
            fixtures.message(
                2,
                str(FIRST + 60),
                "Anna",
                "user7",
                file="voice_messages/audio.ogg",
                media_type="voice_message",
                mime_type="audio/ogg",
                file_size=len(OGG),
                duration_seconds=3,
            ),
        ],
    )
    fixtures.write_document(
        export_dir, fixtures.whole_account_export([chat], user_id=6013)
    )
    (export_dir / "voice_messages").mkdir(parents=True, exist_ok=True)
    (export_dir / "voice_messages" / "audio.ogg").write_bytes(OGG)
    return export_dir


def stored_fingerprint(journal_file: Path) -> str:
    reader = sqlite3.connect(journal_file)
    try:
        return dict(reader.execute("SELECT key, value FROM meta").fetchall())[
            "export_fingerprint"
        ]
    finally:
        reader.close()


def test_the_fingerprint_is_today_s_string_and_a_run_is_not_refused(tmp_path):
    data = tmp_path / "data"
    export_dir = write_voice_export(tmp_path / "export")
    settings = settings_in(data)
    graph = FakeGraph()

    first = asyncio.run(
        run_ingest(
            export_dir,
            settings,
            graph=graph,
            source=media_source(FakeVoiceReader("READY", [fixtures.SENDER_MARKER])),
        )
    )
    assert first.media is not None
    assert first.media.voice_notes == 1
    assert stored_fingerprint(settings.journal_file) == export_fingerprint(
        export_dir, load_export(export_dir)
    )

    # A second run whose transcript differs is not refused: the fingerprint
    # was taken before the documents, so it is today's string.
    second = asyncio.run(
        run_ingest(
            export_dir,
            settings,
            graph=graph,
            source=media_source(FakeVoiceReader("READY", ["different words"])),
        )
    )
    assert second.media.voice_notes == 0  # in the graph already
    assert stored_fingerprint(settings.journal_file) == export_fingerprint(
        export_dir, load_export(export_dir)
    )


def test_the_account_reaches_the_report_of_a_dry_run(tmp_path):
    data = tmp_path / "data"
    export_dir = write_voice_export(tmp_path / "export")
    settings = settings_in(data)
    fake_voice = FakeVoiceReader("READY", ["never asked"])

    report = asyncio.run(
        run_ingest(
            export_dir,
            settings,
            graph=FakeGraph(),
            dry_run=True,
            source=media_source(fake_voice),
        )
    )

    assert report.was_dry_run is True
    assert report.media is not None
    assert report.media.to_read is True
    assert report.media.voice_notes == 1
    assert fake_voice.asked == []


def test_a_source_without_a_step_gives_none(tmp_path):
    data = tmp_path / "data"
    export_dir = write_voice_export(tmp_path / "export")
    settings = settings_in(data)

    report = asyncio.run(
        run_ingest(export_dir, settings, graph=FakeGraph(), source=plain_source())
    )

    assert report.media is None
    assert not (data / "media-cache.db").exists()


def test_the_step_runs_before_the_journal_is_opened(tmp_path):
    data = tmp_path / "data"
    export_dir = write_voice_export(tmp_path / "export")
    settings = settings_in(data)
    graph = FakeGraph()
    # A journal of another export first: one with no media at all.
    plain_chat = fixtures.chat(
        123,
        fixtures.CHAT_MARKER,
        "private_supergroup",
        [
            fixtures.message(number, str(FIRST + number), "Anna", "user7", text="short")
            for number in range(1, 4)
        ],
    )
    plain = tmp_path / "plain"
    fixtures.write_document(
        plain, fixtures.whole_account_export([plain_chat], user_id=6013)
    )
    asyncio.run(run_ingest(plain, settings, graph=graph, source=plain_source()))

    with pytest.raises(IngestError) as refused:
        asyncio.run(
            run_ingest(
                export_dir,
                settings,
                graph=graph,
                source=media_source(FakeVoiceReader("READY", [fixtures.SENDER_MARKER])),
            )
        )

    assert refused.value.code == "EXPORT_CHANGED"
    # The step ran first: the transcript is in the cache, whatever the journal said.
    connection = sqlite3.connect(data / "media-cache.db")
    try:
        rows = connection.execute("SELECT text FROM texts").fetchall()
    finally:
        connection.close()
    assert [row[0] for row in rows] == [fixtures.SENDER_MARKER]


# ---- Task 12: a plain run plans what the graph lacks ----


def spaced(export_dir: Path) -> Path:
    """An export of ten timed messages 25 hours apart, so ten episodes of one message each."""
    chat = fixtures.chat(
        123,
        fixtures.CHAT_MARKER,
        "private_supergroup",
        [
            fixtures.message(
                number,
                str(FIRST + number * 90_000),
                "Anna",
                "user7",
                text=f"words {number}",
            )
            for number in range(1, 11)
        ],
    )
    fixtures.write_document(
        export_dir, fixtures.whole_account_export([chat], user_id=6013)
    )
    return export_dir


def rows_of(journal_file: Path) -> list[tuple]:
    reader = sqlite3.connect(journal_file)
    try:
        return reader.execute(
            "SELECT name, status, attempts FROM episodes ORDER BY start_ordinal"
        ).fetchall()
    finally:
        reader.close()


def test_a_resumed_run_plans_by_coverage_and_its_rows_keep_their_names_and_attempts(
    tmp_path,
):
    data = tmp_path / "data"
    export_dir = spaced(tmp_path / "export")
    settings = settings_in(data)
    graph = FakeGraph()
    asyncio.run(
        run_ingest(
            export_dir,
            settings,
            graph=graph,
            source=media_source(FakeVoiceReader("READY", ["first"])),
        )
    )
    # The third episode fails after the run: its message is not in the graph.
    names_and_states = rows_of(settings.journal_file)
    failed_name = names_and_states[2][0]
    writer = sqlite3.connect(settings.journal_file)
    with writer:
        writer.execute(
            "UPDATE episodes SET status = 'failed', attempts = 1"
            " WHERE start_ordinal = 2"
        )
    writer.close()
    graph.calls.clear()

    second = asyncio.run(
        run_ingest(
            export_dir,
            settings,
            graph=graph,
            source=media_source(FakeVoiceReader("READY", ["second"])),
        )
    )

    # The stretch begins at the failed episode's first message, so its
    # episode carries the name the row already has, and it is sent again.
    sent = [call.name for call in graph.calls]
    assert sent == [failed_name]
    rows = rows_of(settings.journal_file)
    assert [row[0] for row in rows] == [row[0] for row in names_and_states]
    assert rows[0][1:] == ("done", 0)  # a done row keeps its status and attempts
    assert rows[2][1:] == ("done", 1)  # the retried one keeps its attempt count
    assert all(row[1] == "done" for row in rows)
    assert (
        second.chats[0].episodes == 10
    )  # the rows in the journal, not this run's plan
    assert second.ingested_messages() == 10


def test_a_transcript_that_changes_between_runs_sends_each_message_once(tmp_path):
    data = tmp_path / "data"
    export_dir = spaced(tmp_path / "export")
    settings = settings_in(data)
    graph = FakeGraph()

    asyncio.run(
        run_ingest(
            export_dir,
            settings,
            graph=graph,
            source=media_source(FakeVoiceReader("READY", ["first run's words"])),
        )
    )
    assert len(graph.calls) == 10
    graph.calls.clear()

    asyncio.run(
        run_ingest(
            export_dir,
            settings,
            graph=graph,
            source=media_source(FakeVoiceReader("READY", ["utterly different"])),
        )
    )

    assert graph.calls == []  # the graph holds every message; nothing is sent again
    assert rows_of(settings.journal_file)[0][1] == "done"


def test_the_second_run_over_a_finished_export_reads_no_model(tmp_path):
    data = tmp_path / "data"
    export_dir = write_voice_export(tmp_path / "export")
    settings = settings_in(data)
    graph = FakeGraph()
    asyncio.run(
        run_ingest(
            export_dir,
            settings,
            graph=graph,
            source=media_source(FakeVoiceReader("READY", ["the words"])),
        )
    )
    graph.calls.clear()
    fake_voice = FakeVoiceReader("READY", ["never asked"])

    asyncio.run(
        run_ingest(export_dir, settings, graph=graph, source=media_source(fake_voice))
    )

    assert graph.calls == []
    assert fake_voice.asked == []  # no model call, so no child was ever started


def test_the_documents_episodes_are_counted_in_the_media_account(tmp_path):
    data = tmp_path / "data"
    export_dir = tmp_path / "export"
    chat = fixtures.chat(
        123,
        fixtures.CHAT_MARKER,
        "private_supergroup",
        [
            fixtures.message(
                1,
                str(FIRST),
                "Anna",
                "user7",
                file="files/notes.txt",
                file_name="notes.txt",
                file_size=64,
            )
        ],
    )
    fixtures.write_document(
        export_dir, fixtures.whole_account_export([chat], user_id=6013)
    )
    (export_dir / "files").mkdir()
    (export_dir / "files" / "notes.txt").write_text(
        "First line.\n\nSecond line.\n", encoding="utf-8"
    )
    settings = settings_in(data)

    report = asyncio.run(
        run_ingest(
            export_dir,
            settings,
            graph=FakeGraph(),
            source=media_source(FakeVoiceReader("READY", [])),
        )
    )

    assert report.media is not None
    assert report.media.documents == 1
    assert report.media.pieces == 2
    assert report.media.episodes == report.media.episodes_done
    assert report.media.episodes_done >= 1
    assert report.media.episodes_failed == 0
    # The document's conversation takes no row in the table.
    assert all(progress.chat_id == 123 for progress in report.chats)


OLD_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS chats (chat_id INTEGER PRIMARY KEY, kind TEXT NOT NULL, parsed_messages INTEGER NOT NULL, episodes INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS episodes (uuid TEXT PRIMARY KEY, chat_id INTEGER NOT NULL, name TEXT NOT NULL, start_ordinal INTEGER NOT NULL, first_id INTEGER NOT NULL, last_id INTEGER NOT NULL, message_count INTEGER NOT NULL, body_hash TEXT NOT NULL, status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT, updated_at TEXT NOT NULL);
"""


def test_a_journal_of_the_older_build_reads_nothing_and_gives_its_rows_ids(tmp_path):
    data = tmp_path / "data"
    export_dir = write_voice_export(tmp_path / "export")
    settings = settings_in(data)
    # A journal of the older build: no message_ids column, done rows, and
    # today's fingerprint, limits and source.
    data.mkdir()
    connection = sqlite3.connect(data / "ingest.db")
    connection.executescript(OLD_SCHEMA)
    fingerprint = export_fingerprint(export_dir, load_export(export_dir))
    connection.executemany(
        "INSERT INTO meta (key, value) VALUES (?, ?)",
        [
            ("schema_version", "1"),
            ("export_fingerprint", fingerprint),
            ("episode_limits", "20:4000:24"),
            ("source", "telegram"),
            ("source_instance", "user6013"),
        ],
    )
    connection.execute(
        "INSERT INTO chats (chat_id, kind, parsed_messages, episodes) VALUES (456, 'private_supergroup', 2, 1)"
    )
    old_uuid = str(uuid.uuid5(EPISODE_NAMESPACE, "telegram:456#0:1-2"))
    connection.execute(
        "INSERT INTO episodes (uuid, chat_id, name, start_ordinal, first_id,"
        " last_id, message_count, body_hash, status, attempts, updated_at)"
        " VALUES (?, 456, 'telegram:456#0:1-2', 0, 1, 2, 2, 'hash',"
        " 'done', 0, '2026-01-01T00:00:00')",
        (old_uuid,),
    )
    connection.commit()
    connection.close()

    graph = FakeGraph()
    fake_voice = FakeVoiceReader("READY", ["never asked"])
    report = asyncio.run(
        run_ingest(export_dir, settings, graph=graph, source=media_source(fake_voice))
    )

    # The step read nothing: the run cannot know what the graph holds.
    assert fake_voice.asked == []
    # The done row is never sent again.
    assert all(call.uuid != old_uuid for call in graph.calls)
    # Every row was given its ids.
    reader = sqlite3.connect(settings.journal_file)
    try:
        found = reader.execute(
            "SELECT uuid, message_ids FROM episodes ORDER BY uuid"
        ).fetchall()
    finally:
        reader.close()
    assert {uuid for uuid, ids in found if ids is None} == set()
    assert report.chats[0].episodes == 1  # the row, in the journal
