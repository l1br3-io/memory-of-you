"""A voice note to a transcript (SPEC-telegram-media.md, Task 6): the state of speech passing through, the engine made once before any decode, the pieces one after the other, the marker at the cap, and the two ways a note is left.

Every test stands on the fakes of `tests/memory_of_you/fakes/media.py`; no
real engine and no child is started.
"""

import asyncio
from pathlib import Path

import pytest

from memory_of_you.media import Left, MediaError
from memory_of_you.media.settings import MediaSettings
from memory_of_you.media.voice import VoiceReader
from tests.memory_of_you.fakes.media import (
    FakeDecoder,
    FakeRecognizer,
    made_once,
    never_made,
)

NOTE = b"ogg bytes"


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    """No MOY_* variable leaks in from the shell: the tests build their settings."""
    from os import environ

    for name in list(environ):
        if name.startswith("MOY_"):
            monkeypatch.delenv(name)


def _settings(
    tmp_path: Path, *, encoder=None, decoder=None, tokens=None, **media
) -> MediaSettings:
    return MediaSettings(
        data_dir=tmp_path,
        speech_encoder=encoder,
        speech_decoder=decoder,
        speech_tokens=tokens,
        **media,
    )


def _ready(tmp_path: Path, **media) -> MediaSettings:
    parts = []
    for name in ("encoder.onnx", "decoder.onnx", "tokens.txt"):
        path = tmp_path / name
        path.write_bytes(b"model")
        parts.append(path)
    return _settings(
        tmp_path, encoder=parts[0], decoder=parts[1], tokens=parts[2], **media
    )


# ---- The three answers of state(), passing through ----


def test_the_state_of_speech_passes_through(tmp_path):
    off = VoiceReader(_settings(tmp_path))
    some = _settings(tmp_path, encoder=tmp_path / "e.onnx", decoder=tmp_path / "d.onnx")
    not_ready = VoiceReader(_settings(tmp_path, encoder=tmp_path / "e.onnx"))

    assert off.state().state == "OFF"
    assert not_ready.state().state == "NOT_READY"
    assert VoiceReader(_ready(tmp_path)).state().state == "READY"
    assert VoiceReader(some).state().state == "NOT_READY"


# ---- The engine, made once, before any note is decoded ----


def test_an_engine_that_cannot_be_made_stops_the_note_before_any_decode(tmp_path):
    decoder = FakeDecoder(45)
    reader = VoiceReader(
        _ready(tmp_path),
        make=never_made(RuntimeError("no engine")),
        decoder=lambda program: decoder,
    )

    with pytest.raises(MediaError) as raised:
        asyncio.run(reader.transcribe(NOTE))

    assert raised.value.code == "MEDIA_ENGINE_FAILED"
    assert decoder.asked == []


def test_a_program_that_is_missing_stops_the_note_before_the_engine_is_made(tmp_path):
    make = made_once(FakeRecognizer(["one"]))
    reader = VoiceReader(
        _ready(tmp_path, media_ffmpeg="no-such-media-program-xyz"), make=make
    )

    with pytest.raises(MediaError) as raised:
        asyncio.run(reader.transcribe(NOTE))

    assert raised.value.code == "MEDIA_DECODER_MISSING"
    assert make.calls == []


def test_the_engine_is_made_once_and_the_program_looked_up_once(tmp_path):
    make = made_once(FakeRecognizer(["one", "two", "three", "four"]))
    reader = VoiceReader(
        _ready(tmp_path), make=make, decoder=lambda program: FakeDecoder(30)
    )

    asyncio.run(reader.transcribe(NOTE))
    asyncio.run(reader.transcribe(NOTE))

    assert len(make.calls) == 1


# ---- The pieces, one after the other, joined by a space ----


def test_the_pieces_are_decoded_one_after_the_other_and_joined_by_a_space(tmp_path):
    decoder = FakeDecoder(50)
    recognizer = FakeRecognizer(["one", "two", "three"])
    reader = VoiceReader(
        _ready(tmp_path), make=made_once(recognizer), decoder=lambda program: decoder
    )

    transcript = asyncio.run(reader.transcribe(NOTE))

    assert transcript == "one two three"
    # A note of 50 seconds is cut into 20, 20 and 10: three decodes, in order.
    assert recognizer.seen == [20 * 16_000, 20 * 16_000, 10 * 16_000]
    assert decoder.asked == [(NOTE, 600)]  # the cap, once, whatever the note


def test_the_cap_is_what_the_child_is_asked_for(tmp_path):
    decoder = FakeDecoder(10)
    reader = VoiceReader(
        _ready(tmp_path, media_voice_max_seconds=125),
        make=made_once(FakeRecognizer(["one"])),
        decoder=lambda program: decoder,
    )

    asyncio.run(reader.transcribe(NOTE))

    assert decoder.asked == [(NOTE, 125)]


# ---- The marker at the cap ----


def test_a_note_over_the_cap_ends_with_the_marker_of_the_cap(tmp_path):
    reader = VoiceReader(
        _ready(tmp_path, media_voice_max_seconds=125),
        make=made_once(FakeRecognizer(["words"])),
        decoder=lambda program: FakeDecoder(200),
    )

    transcript = asyncio.run(reader.transcribe(NOTE, seconds=200))

    assert transcript == "words [cut at 2:05]"


def test_a_note_within_the_cap_ends_without_a_marker(tmp_path):
    reader = VoiceReader(
        _ready(tmp_path, media_voice_max_seconds=125),
        make=made_once(FakeRecognizer(["words"])),
        decoder=lambda program: FakeDecoder(100),
    )

    transcript = asyncio.run(reader.transcribe(NOTE, seconds=100))

    assert transcript == "words"


# ---- The ways a note is left ----


def test_an_engine_that_raises_on_a_piece_leaves_the_note_engine(tmp_path):
    recognizer = FakeRecognizer(["one"], raises_on=1)
    reader = VoiceReader(
        _ready(tmp_path),
        make=made_once(recognizer),
        decoder=lambda program: FakeDecoder(50),
    )

    with pytest.raises(Left) as raised:
        asyncio.run(reader.transcribe(NOTE))

    assert raised.value.reason == "engine"


def test_a_transcript_that_tidies_to_nothing_leaves_the_note_no_text(tmp_path):
    recognizer = FakeRecognizer(["", "   ", "\x07"])
    reader = VoiceReader(
        _ready(tmp_path),
        make=made_once(recognizer),
        decoder=lambda program: FakeDecoder(50),
    )

    with pytest.raises(Left) as raised:
        asyncio.run(reader.transcribe(NOTE))

    assert raised.value.reason == "no text"
