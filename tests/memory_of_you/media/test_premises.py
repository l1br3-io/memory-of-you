"""The nine facts the module stands on, each pinned before any line of it is written (SPEC-telegram-media.md, Task 1; the stop rules are the chunk's).

No file under `src/` is changed here: every test reads the base as it is,
and a red one stops the run before Task 2.
"""

import dataclasses
import inspect
import shutil
import sqlite3
import sys
import tomllib
import unicodedata
from hashlib import sha256
from os import environ
from pathlib import Path

import pytest
from pydantic import Field

from memory_of_you.files import FileText
from memory_of_you.files.folder import _file_id, _kind
from memory_of_you.files.text_file import read_file, split
from memory_of_you.ingest.episodes import plan_chat
from memory_of_you.ingest.settings import IngestSettings
from memory_of_you.settings import AppSettings
from memory_of_you.speech import Transcriber
from memory_of_you.speech.settings import SpeechSettings
from memory_of_you.telegram_export import Export
from memory_of_you.telegram_export.model import Chat, ChatKind, Message, MessageKind

LOCK = Path(__file__).resolve().parents[3] / "uv.lock"
CACHE_TABLE = (
    "CREATE TABLE IF NOT EXISTS texts"
    " (key TEXT PRIMARY KEY, text TEXT NOT NULL, made_at TEXT NOT NULL)"
)


@pytest.fixture(autouse=True)
def no_moy_variables(monkeypatch):
    """No MOY_* variable leaks in from the shell: the premises read defaults."""
    for name in list(environ):
        if name.startswith("MOY_"):
            monkeypatch.delenv(name)


def _a_message(text: str = "hello") -> Message:
    return Message(
        chat_id=1,
        id=2,
        at=None,
        kind=MessageKind.MESSAGE,
        sender_id="user1",
        sender="Ann",
        is_mine=False,
        text=text,
        reply_to=None,
        edited_at=None,
        forwarded_from=None,
        media_type=None,
    )


# ---- Premise 1: the lock holds sherpa-onnx at 2.0.4 ----


def test_the_lock_holds_sherpa_onnx_at_2_0_4():
    with LOCK.open("rb") as handle:
        lock = tomllib.load(handle)
    found = {
        package["name"]: package["version"]
        for package in lock["package"]
        if package["name"] == "sherpa-onnx"
    }
    assert found == {"sherpa-onnx": "2.0.4"}


# ---- Premise 2: Message is a frozen dataclass, replace makes the new line ----


def test_a_message_is_frozen_and_replace_gives_a_new_message():
    message = _a_message()
    with pytest.raises(dataclasses.FrozenInstanceError):
        message.text = "changed"
    edited = dataclasses.replace(message, text="[voice_message] spoken words")
    assert edited.text == "[voice_message] spoken words"
    assert (
        edited.chat_id,
        edited.id,
        edited.at,
        edited.kind,
        edited.sender_id,
        edited.sender,
        edited.is_mine,
        edited.reply_to,
        edited.edited_at,
        edited.forwarded_from,
        edited.media_type,
    ) == (
        message.chat_id,
        message.id,
        message.at,
        message.kind,
        message.sender_id,
        message.sender,
        message.is_mine,
        message.reply_to,
        message.edited_at,
        message.forwarded_from,
        message.media_type,
    )
    assert message.text == "hello"


# ---- Premise 3: read_file takes a path the test names; split gives strings ----


def test_read_file_reads_one_named_text_file_and_split_gives_strings(tmp_path):
    settings = IngestSettings(data_dir=tmp_path)
    path = tmp_path / "docs" / "notes.txt"
    path.parent.mkdir()
    path.write_text("First paragraph.\n\nSecond one.\n", encoding="utf-8")

    file_text = read_file(path, "text", settings)

    assert isinstance(file_text, FileText)
    assert file_text.text == "First paragraph.\n\nSecond one.\n"
    pieces = split(file_text.text, settings)
    assert isinstance(pieces, tuple)
    assert all(isinstance(piece, str) for piece in pieces)
    assert pieces == ("First paragraph.", "Second one.")


# ---- Premise 4: Export.of, plan_chat's start, and the two helpers ----


def test_export_of_builds_an_export_from_conversations_and_messages():
    chat = Chat(id=7, name="Trip", kind=ChatKind.PERSONAL_CHAT)
    message = _a_message()

    export = Export.of(None, [chat], {7: [message]})

    assert export.chats == [chat]
    assert export.messages(7) == (message,)
    assert export.message_count() == 1


def test_plan_chat_takes_start_as_a_keyword_with_the_default_zero():
    start = inspect.signature(plan_chat).parameters["start"]
    assert start.kind is inspect.Parameter.KEYWORD_ONLY
    assert start.default == 0


def test_local_files_holds_the_kind_and_the_path_id_as_functions():
    # The signatures as they are found today, written down (Task 1, premise 4).
    assert str(inspect.signature(_kind)) == "(path: str) -> str | None"
    assert _kind("notes.md") == "text"
    assert _kind("report.PDF") == "pdf"
    assert _kind("archive.tar") is None
    assert str(inspect.signature(_file_id)) == "(path: str) -> int"
    path = "a/notes.md"
    expected = int.from_bytes(
        sha256(unicodedata.normalize("NFC", path).encode("utf-8")).digest()[:6], "big"
    )
    assert _file_id(path) == expected
    assert len(str(expected)) <= 15


# ---- Premise 5: the state of speech, and sherpa_onnx stays out ----


def _speech_settings(tmp_path, *, encoder=None, decoder=None, tokens=None):
    return SpeechSettings(
        data_dir=tmp_path,
        speech_encoder=encoder,
        speech_decoder=decoder,
        speech_tokens=tokens,
    )


def test_the_transcriber_state_answers_the_three_ways_and_never_raises(tmp_path):
    none = _speech_settings(tmp_path)
    some = _speech_settings(
        tmp_path, encoder=tmp_path / "e.onnx", decoder=tmp_path / "d.onnx"
    )
    encoder = tmp_path / "encoder.onnx"
    decoder = tmp_path / "decoder.onnx"
    tokens = tmp_path / "tokens.txt"
    for path in (encoder, decoder, tokens):
        path.write_bytes(b"model")
    ready = _speech_settings(tmp_path, encoder=encoder, decoder=decoder, tokens=tokens)

    assert Transcriber(none).state().state == "OFF"
    assert Transcriber(some).state().state == "NOT_READY"
    assert Transcriber(ready).state().state == "READY"


def test_importing_speech_and_whisper_leaves_sherpa_onnx_out(monkeypatch):
    monkeypatch.delitem(sys.modules, "sherpa_onnx", raising=False)

    import memory_of_you.speech  # noqa: F401 - the import is the test
    from memory_of_you.speech import whisper  # noqa: F401 - likewise

    assert "sherpa_onnx" not in sys.modules


# ---- Premise 6: pydantic takes a class of two bases that share no field ----


class _MediaLike(AppSettings):
    media_like_field: str = "m"
    media_like_capped: int = Field(default=600, ge=1)


class _GraphLike(AppSettings):
    graph_like_field: str = "g"


class _Joined(_MediaLike, _GraphLike):
    pass


def test_pydantic_accepts_a_class_of_two_bases_that_share_no_field_name(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("MOY_MEDIA_LIKE_FIELD", "taken")
    monkeypatch.setenv("MOY_GRAPH_LIKE_FIELD", "held")

    joined = _Joined(data_dir=tmp_path)

    assert joined.media_like_field == "taken"
    assert joined.graph_like_field == "held"
    assert joined.media_like_capped == 600
    assert {"media_like_field", "media_like_capped", "graph_like_field"} <= set(
        _Joined.model_fields
    )


# ---- Premise 7: a stretch from an episode's first message keeps its name ----


def test_a_stretch_planned_from_an_episodes_first_message_keeps_its_name():
    settings = IngestSettings(
        episode_max_messages=2, episode_max_chars=4000, episode_max_gap_hours=24
    )
    chat = Chat(id=42, name=None, kind=ChatKind.PRIVATE_GROUP)
    messages = tuple(
        Message(
            chat_id=42,
            id=number,
            at=None,
            kind=MessageKind.MESSAGE,
            sender_id="user1",
            sender="Ann",
            is_mine=False,
            text=f"word {number}",
            reply_to=None,
            edited_at=None,
            forwarded_from=None,
            media_type=None,
        )
        for number in range(1, 5)
    )

    whole = plan_chat(chat, messages, settings)
    assert [plan.message_count for plan in whole] == [2, 2]
    stretch = plan_chat(chat, messages[2:], settings, start=2)

    assert len(stretch) == 1
    assert stretch[0].name == whole[1].name
    assert stretch[0].body == whole[1].body
    assert stretch[0].message_count == whole[1].message_count


# ---- Premise 8: shutil.which resolves an absolute executable, and no more ----


def test_shutil_which_resolves_an_absolute_executable_and_refuses_the_rest(tmp_path):
    program = tmp_path / "tool"
    program.write_text("#!/bin/sh\nexit 0\n")
    program.chmod(0o755)
    assert shutil.which(str(program)) == str(program)

    assert shutil.which(str(tmp_path / "missing")) is None

    quiet = tmp_path / "quiet"
    quiet.write_text("#!/bin/sh\nexit 0\n")
    quiet.chmod(0o000)
    try:
        assert shutil.which(str(quiet)) is None
    finally:
        quiet.chmod(0o644)

    assert shutil.which("no-such-program-anywhere") is None


# ---- Premise 9: a closed rollback cache reads read-only, untouched ----


def _make_cache(path: Path) -> None:
    """A cache as Behaviour 15 makes it: the rollback mode, one table, two rows."""
    connection = sqlite3.connect(path)
    connection.execute(CACHE_TABLE)
    with connection:
        connection.executemany(
            "INSERT INTO texts (key, text, made_at) VALUES (?, ?, ?)",
            [
                ("k1", "first", "2027-01-01T00:00:00"),
                ("k2", "second", "2027-01-01T00:00:01"),
            ],
        )
    connection.close()


def _read_only(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)


def test_a_closed_cache_reads_read_only_untouched_in_a_writable_directory(tmp_path):
    cache = tmp_path / "media-cache.db"
    _make_cache(cache)
    before = cache.read_bytes()

    connection = _read_only(cache)
    rows = connection.execute(
        "SELECT key, text, made_at FROM texts ORDER BY key"
    ).fetchall()
    connection.close()

    assert rows == [
        ("k1", "first", "2027-01-01T00:00:00"),
        ("k2", "second", "2027-01-01T00:00:01"),
    ]
    assert cache.read_bytes() == before
    assert sorted(entry.name for entry in tmp_path.iterdir()) == ["media-cache.db"]


def test_a_closed_cache_reads_read_only_in_a_directory_no_run_can_write_to(tmp_path):
    folder = tmp_path / "sealed"
    folder.mkdir()
    cache = folder / "media-cache.db"
    _make_cache(cache)
    before = cache.read_bytes()

    folder.chmod(0o500)
    try:
        connection = _read_only(cache)
        rows = connection.execute("SELECT key FROM texts ORDER BY key").fetchall()
        connection.close()
    finally:
        folder.chmod(0o700)

    assert [row[0] for row in rows] == ["k1", "k2"]
    assert cache.read_bytes() == before
    assert sorted(entry.name for entry in folder.iterdir()) == ["media-cache.db"]
