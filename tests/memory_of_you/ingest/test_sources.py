"""Tests for memory_of_you.ingest.sources: the source, the id rule, the registry, the journal file of each source and the journal pinned to one source, and the synthetic source the tests stand on (SPEC-sources.md, Behaviour 1, 2, 7 to 9)."""

import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from memory_of_you.errors import MoyError
from memory_of_you.files import FILES, read_folder
from memory_of_you.files.fingerprint import folder_fingerprint
from memory_of_you.ingest import (
    KNOWN,
    TELEGRAM,
    TELEGRAM_ID,
    TELEGRAM_TITLE,
    EpisodePlan,
    IngestError,
    IngestSettings,
    Source,
    find_source,
    journal_file_for,
    label_of,
    open_journal,
)
from memory_of_you.ingest.episodes import HEADER_PREFIX
from memory_of_you.ingest.journal import (
    FINGERPRINT_KEY,
    LIMITS_KEY,
    SCHEMA,
    SCHEMA_VERSION,
    SOURCE_KEY,
    export_fingerprint,
)
from memory_of_you.ingest.source import SOURCE_ID, Account, Reading
from memory_of_you.ingest.sources import (
    read_export,
    reading_fingerprint,
    telegram_instance,
)
from memory_of_you.media.reader import MediaReader
from memory_of_you.telegram_export import Chat, ChatKind, Export, load_export
from memory_of_you.telegram_export.model import Conversation
from tests.memory_of_you.fakes.source import (
    SAMPLE,
    SAMPLE_FILE,
    Thread,
    read_sample,
    sample_fingerprint,
    write_sample,
)
from tests.memory_of_you.ingest.test_runner import two_chats, write_export

WORK = Chat(123, "Work group", ChatKind.PRIVATE_SUPERGROUP)
TRIP = Thread(7, "Trip plans")
TELEGRAMS = "48213:1709628000000000000:2:40"
THE_SAMPLES = "516:1700000000000000000:1:1"
LIMITS = "20:4000:24"
OLD_EPISODE = (
    "INSERT INTO episodes (uuid, chat_id, name, start_ordinal, first_id, last_id,"
    " message_count, body_hash, status, updated_at)"
    " VALUES ('uuid-1', 123, 'telegram:123#0:1-1', 0, 1, 1, 1, 'hash', 'done',"
    " '2026-12-20T00:00:00+00:00')"
)


@pytest.fixture(autouse=True)
def no_moy_variables(monkeypatch):
    """No MOY_* variable leaks in from the shell."""
    for name in list(os.environ):
        if name.startswith("MOY_"):
            monkeypatch.delenv(name)


def source(
    source_id: str = "sample", label: str = "Sample", title: str = "Sample thread"
) -> Source:
    """A source of the given id, label and title, reading nothing."""
    return Source(source_id, label, title, read_sample, sample_fingerprint)


def settings_in(data_dir, **overrides) -> IngestSettings:
    return IngestSettings(data_dir=data_dir, **overrides)


def old_journal(journal_file, episode: bool = True) -> None:
    """A journal as the old build would leave it, by raw SQL: the tables, the fingerprint, the version and the limits, an episode as asked, and no `source` row."""
    connection = sqlite3.connect(journal_file)
    connection.execute("PRAGMA journal_mode = WAL")
    connection.executescript(SCHEMA)
    connection.executemany(
        "INSERT INTO meta (key, value) VALUES (?, ?)",
        [
            (FINGERPRINT_KEY, TELEGRAMS),
            ("schema_version", SCHEMA_VERSION),
            (LIMITS_KEY, LIMITS),
        ],
    )
    if episode:
        connection.execute(OLD_EPISODE)
    connection.commit()
    connection.close()


def meta(journal_file) -> dict[str, str]:
    reader = sqlite3.connect(journal_file)
    try:
        return dict(reader.execute("SELECT key, value FROM meta").fetchall())
    finally:
        reader.close()


def episodes(journal_file) -> list[tuple]:
    reader = sqlite3.connect(journal_file)
    try:
        return reader.execute("SELECT * FROM episodes ORDER BY uuid").fetchall()
    finally:
        reader.close()


def one_file(tmp_path) -> tuple[IngestSettings, Path]:
    """Settings with the journal configured to one file, so every source is offered the same journal."""
    journal_file = tmp_path / "mine.db"
    return settings_in(tmp_path, journal_path=journal_file), journal_file


def made_by(source_id: str, settings: IngestSettings) -> None:
    """Let `source_id` make the journal at the configured file, holding one chat and one episode, and close it."""
    sample = source_id != TELEGRAM_ID
    with open_journal(
        settings, THE_SAMPLES if sample else TELEGRAMS, source_id
    ) as journal:
        journal.record_chat(TRIP if sample else WORK, 1, 1)
        journal.record_episodes(
            [
                plan(
                    "sample:7#0:1-1" if sample else "telegram:123#0:1-1",
                    7 if sample else 123,
                )
            ]
        )


def plan(name: str, chat_id: int) -> EpisodePlan:
    return EpisodePlan(
        uuid=f"uuid-{name}",
        name=name,
        chat_id=chat_id,
        start_ordinal=0,
        first_id=1,
        last_id=1,
        message_count=1,
        message_ids=(1,),
        body="body",
        body_hash="hash",
        reference_time=datetime(2024, 3, 5, tzinfo=UTC),
        source_description="description",
    )


# ---- The id rule (abuse, first): what cannot be a source ----


@pytest.mark.parametrize(
    "bad",
    [
        "Files",
        "TELEGRAM",
        "../x",
        "a b",
        "",
        "a" * 17,
        "a\nb",
        "1abc",
        "_abc",
    ],
    ids=[
        "a-capital",
        "an-upper-case-word",
        "a-path",
        "a-space",
        "empty",
        "seventeen-characters",
        "a-line-break",
        "a-digit-first",
        "an-underscore-first",
    ],
)
def test_an_id_that_breaks_the_rule_is_refused_as_the_source_is_built(bad):
    with pytest.raises(ValueError):
        source(bad)


@pytest.mark.parametrize("good", ["t", "telegram", "sample", "a1_b2", "a" * 16])
def test_an_id_that_fits_the_rule_is_kept_whole(good):
    assert source(good).id == good


def test_the_rule_is_whole_and_not_a_beginning():
    assert SOURCE_ID.fullmatch("sample") is not None
    assert SOURCE_ID.fullmatch("sample more") is None


@pytest.mark.parametrize(
    "bad",
    ["", " Sample thread", "Sample thread ", "Note: hello", "Two\nlines"],
    ids=[
        "empty",
        "a-leading-space",
        "a-trailing-space",
        "a-colon-and-space",
        "a-line-break",
    ],
)
def test_a_title_a_header_could_not_read_back_is_refused(bad):
    with pytest.raises(ValueError):
        source(title=bad)


@pytest.mark.parametrize("bad", ["", "Two\nlines"], ids=["empty", "a-line-break"])
def test_a_label_that_is_no_line_is_refused(bad):
    with pytest.raises(ValueError):
        source(label=bad)


# ---- The sources this build knows ----


def test_telegram_and_files_are_the_sources_this_build_knows():
    assert TELEGRAM_ID == "telegram"
    assert TELEGRAM_TITLE == "Telegram chat"
    assert TELEGRAM == Source(
        TELEGRAM_ID,
        "Telegram",
        TELEGRAM_TITLE,
        read_export,
        reading_fingerprint,
        instance=telegram_instance,
        media=MediaReader(),
    )
    assert FILES == Source(
        "files", "Files", "File", read_folder, folder_fingerprint, form="document"
    )
    assert KNOWN == (TELEGRAM, FILES)


def test_the_header_prefix_is_the_title_and_is_what_it_was():
    assert HEADER_PREFIX == "# Telegram chat "
    assert HEADER_PREFIX == f"# {TELEGRAM_TITLE} "


# ---- Telegram reads into a reading (Task 3) ----


def test_telegrams_read_gives_a_reading_whose_account_is_empty(tmp_path):
    export_dir = write_export(tmp_path, two_chats())

    reading = TELEGRAM.read(export_dir, settings_in(tmp_path / "data"))

    assert isinstance(reading, Reading)
    assert reading.account == Account()
    assert reading.export == load_export(export_dir)


def test_telegrams_fingerprint_is_the_exports_own_string_read_from_the_reading(
    tmp_path,
):
    export_dir = write_export(tmp_path, two_chats())
    reading = TELEGRAM.read(export_dir, settings_in(tmp_path / "data"))

    assert TELEGRAM.fingerprint(export_dir, reading) == export_fingerprint(
        export_dir, load_export(export_dir)
    )


# ---- The registry ----

ADDED = (TELEGRAM, SAMPLE)


def test_a_source_is_found_by_its_id_and_an_unknown_one_is_not():
    assert find_source("telegram", KNOWN) is TELEGRAM
    assert find_source("sample", KNOWN) is None
    assert find_source("sample", ADDED) is SAMPLE


def test_a_label_is_the_registrys_or_the_id_itself():
    assert label_of("telegram", KNOWN) == "Telegram"
    # `files` is the source the next module adds, so the unknown id here is one
    # no build knows.
    assert label_of("notes", KNOWN) == "notes"
    assert label_of("sample", ADDED) == "Sample"


# ---- The journal file of each source ----


def test_without_a_configured_path_each_source_has_its_own_journal_file(tmp_path):
    settings = IngestSettings(data_dir=tmp_path)

    assert journal_file_for(settings) == tmp_path / "ingest.db"
    assert journal_file_for(settings, TELEGRAM_ID) == tmp_path / "ingest.db"
    assert journal_file_for(settings, "sample") == tmp_path / "ingest-sample.db"


def test_a_configured_path_is_the_journal_file_of_every_source(tmp_path):
    configured = tmp_path / "elsewhere" / "mine.db"
    settings = IngestSettings(data_dir=tmp_path, journal_path=configured)

    assert journal_file_for(settings) == configured
    assert journal_file_for(settings, "sample") == configured


# ---- A conversation, as the pipeline reads one ----


def test_a_telegram_chat_and_the_samples_thread_are_conversations(tmp_path):
    write_sample(tmp_path)

    assert isinstance(WORK, Conversation)
    reading = read_sample(tmp_path, settings_in(tmp_path))
    assert isinstance(reading.export.chats[0], Conversation)


def test_export_of_builds_an_export_any_reader_can_give(tmp_path):
    write_sample(tmp_path)
    line = read_sample(tmp_path, settings_in(tmp_path)).export.messages(7)[0]

    export = Export.of(1, [TRIP], {7: (line,)})

    assert export.owner_id == 1
    assert export.chats == [TRIP]
    assert export.messages(7) == (line,)
    assert export.message_count() == 1


# ---- The synthetic source ----


def test_the_sample_is_the_source_the_spec_names():
    assert SAMPLE == Source(
        "sample", "Sample", "Sample thread", read_sample, sample_fingerprint
    )
    assert (SAMPLE_FILE, SAMPLE.id, SAMPLE.label, SAMPLE.title) == (
        "sample.json",
        "sample",
        "Sample",
        "Sample thread",
    )


def test_the_sample_reads_its_file_into_the_canonical_stream(tmp_path):
    write_sample(tmp_path)

    export = read_sample(tmp_path, settings_in(tmp_path)).export

    (thread,) = export.chats
    assert (thread.id, thread.name, str(thread.kind)) == (7, "Trip plans", "thread")
    (line,) = export.messages(7)
    assert (line.chat_id, line.id, line.text) == (7, 1, "Book the train")
    assert line.at == datetime(2024, 5, 3, 9, 0, tzinfo=UTC)
    assert line.is_mine is True
    assert export.message_count() == 1


def test_a_folder_without_the_file_is_the_samples_own_error(tmp_path):
    with pytest.raises(MoyError) as raised:
        read_sample(tmp_path, settings_in(tmp_path))

    assert raised.value.code == "SAMPLE_NOT_FOUND"


def test_the_samples_fingerprint_is_its_files_size_time_and_two_counts(tmp_path):
    write_sample(tmp_path)
    reading = read_sample(tmp_path, settings_in(tmp_path))
    stat = (tmp_path / SAMPLE_FILE).stat()

    assert (
        sample_fingerprint(tmp_path, reading)
        == f"{stat.st_size}:{stat.st_mtime_ns}:1:1"
    )


# ---- The journal of a source (Behaviour 7 to 9) ----
#
# Two sources meet on one journal only when the journal setting names a file, so
# each test here configures one.


def test_premise_an_old_journal_holding_telegrams_episodes_is_telegrams(tmp_path):
    settings, journal_file = one_file(tmp_path)
    old_journal(journal_file)
    before = journal_file.read_bytes()
    rows = episodes(journal_file)

    # The synthetic source is refused on it, and the file is as it was.
    with pytest.raises(IngestError) as raised:
        open_journal(settings, TELEGRAMS, SAMPLE.id)

    assert raised.value.code == "SOURCE_CHANGED"
    assert journal_file.read_bytes() == before
    # A Telegram run adopts it: the row is written and no episode row moves.
    with open_journal(settings, TELEGRAMS):
        pass

    assert meta(journal_file)[SOURCE_KEY] == "telegram"
    assert episodes(journal_file) == rows


@pytest.mark.parametrize(
    "source_id", [TELEGRAM_ID, SAMPLE.id], ids=["telegram", "the-sample"]
)
def test_an_old_journal_with_no_episode_takes_this_runs_source(tmp_path, source_id):
    settings, journal_file = one_file(tmp_path)
    old_journal(journal_file, episode=False)

    # The fingerprint row is the old export's and stays, so the run shows that fingerprint.
    with open_journal(settings, TELEGRAMS, source_id):
        pass

    assert meta(journal_file)[SOURCE_KEY] == source_id


def test_an_adopted_journal_keeps_the_fingerprint_it_was_written_with(tmp_path):
    settings, journal_file = one_file(tmp_path)
    old_journal(journal_file, episode=False)

    with pytest.raises(IngestError) as raised:
        open_journal(settings, THE_SAMPLES, SAMPLE.id)

    assert raised.value.code == "EXPORT_CHANGED"


def test_a_new_journal_writes_its_source_as_it_writes_the_fingerprint(tmp_path):
    with open_journal(settings_in(tmp_path), TELEGRAMS, TELEGRAM_ID):
        pass

    written = meta(tmp_path / "ingest.db")
    assert written == {
        SOURCE_KEY: "telegram",
        FINGERPRINT_KEY: TELEGRAMS,
        "schema_version": "2",
        LIMITS_KEY: LIMITS,
    }


def test_a_source_s_journal_is_made_at_the_file_of_that_source(tmp_path):
    with open_journal(settings_in(tmp_path), THE_SAMPLES, SAMPLE.id) as journal:
        journal.record_chat(TRIP, 1, 1)

    assert not (tmp_path / "ingest.db").exists()
    assert meta(tmp_path / "ingest-sample.db")[SOURCE_KEY] == "sample"
    # Telegram's own file is still `ingest.db`.
    with open_journal(settings_in(tmp_path), TELEGRAMS):
        pass

    assert meta(tmp_path / "ingest.db")[SOURCE_KEY] == "telegram"


@pytest.mark.parametrize(
    "made,opened,fingerprint",
    [
        (SAMPLE.id, TELEGRAM_ID, TELEGRAMS),
        (TELEGRAM_ID, SAMPLE.id, THE_SAMPLES),
    ],
    ids=["the-samples-given-to-telegram", "telegrams-given-to-the-sample"],
)
def test_a_journal_of_another_source_is_refused_and_left_as_it_was(
    tmp_path, made, opened, fingerprint
):
    settings, journal_file = one_file(tmp_path)
    made_by(made, settings)
    before = journal_file.read_bytes()
    rows = episodes(journal_file)

    with pytest.raises(IngestError) as raised:
        open_journal(settings, fingerprint, opened)

    assert raised.value.code == "SOURCE_CHANGED"
    assert raised.value.message == "The journal belongs to another source"
    assert (
        raised.value.hint == f"Point the journal setting at a file for {opened} alone"
    )
    assert "graph" not in raised.value.hint
    assert journal_file.read_bytes() == before
    assert episodes(journal_file) == rows


def test_a_journal_of_the_same_source_and_another_export_is_still_export_changed(
    tmp_path,
):
    settings, _ = one_file(tmp_path)
    made_by(SAMPLE.id, settings)

    with pytest.raises(IngestError) as raised:
        open_journal(settings, "another:1:1:1", SAMPLE.id)

    assert raised.value.code == "EXPORT_CHANGED"


def test_record_chat_takes_a_conversation_and_reads_str_of_its_kind(tmp_path):
    with open_journal(settings_in(tmp_path), TELEGRAMS) as journal:
        journal.record_chat(WORK, 10, 2)
        journal.record_chat(TRIP, 3, 1)

    reader = sqlite3.connect(tmp_path / "ingest.db")
    try:
        found = reader.execute(
            "SELECT chat_id, kind, parsed_messages, episodes FROM chats ORDER BY chat_id"
        ).fetchall()
    finally:
        reader.close()

    assert found == [(7, "thread", 3, 1), (123, "private_supergroup", 10, 2)]


def test_the_tables_are_as_they_were_and_chats_is_keyed_by_chat_id_alone(tmp_path):
    journal_file = tmp_path / "ingest.db"
    with open_journal(settings_in(tmp_path), TELEGRAMS):
        pass

    reader = sqlite3.connect(journal_file)
    try:
        keys = reader.execute(
            "SELECT name, pk FROM pragma_table_info('chats') WHERE pk != 0"
        ).fetchall()
        version = reader.execute(
            "SELECT value FROM meta WHERE key = 'schema_version'"
        ).fetchone()
    finally:
        reader.close()

    assert SCHEMA_VERSION == "2"
    assert keys == [("chat_id", 1)]
    assert version == ("2",)
