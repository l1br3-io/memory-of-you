"""The step in the run (SPEC-telegram-media.md, Task 11): the fingerprint taken before the documents, the account in the report, a source with no step, and the step before the journal is opened.

Every test runs against a made export of a few entries and one voice note of
a few bytes; the engine is a fake; the graph is the fake graph. No model is
called and no child is started.
"""

import asyncio
import sqlite3
from os import environ
from pathlib import Path

import pytest

from memory_of_you.ingest import IngestError, IngestSettings, Source, run_ingest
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
