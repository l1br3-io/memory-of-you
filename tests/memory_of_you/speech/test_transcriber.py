"""The transcriber: what health says, the one lock, the load on first use, and the decode in the threadpool.

The warnings are the only records the transcriber writes, and neither one
holds a path, a sample or a word of a transcript.
"""

import asyncio
import logging
import sys
from pathlib import Path

import pytest

from memory_of_you.speech.audio import BadWav
from memory_of_you.speech.settings import SpeechSettings
from memory_of_you.speech.transcriber import SpeechError, Transcriber
from tests.memory_of_you.fakes.speech import (
    BlockingRecognizer,
    FakeFactory,
    FakeRecognizer,
)
from tests.memory_of_you.speech.fixtures import wav_bytes

LOGGER = "memory_of_you.speech.transcriber"
A_WAV = wav_bytes(frames=b"\x00\x01")  # one frame of one sample


def a_file(tmp_path: Path, name: str) -> Path:
    """A regular file the settings can name."""
    path = tmp_path / name
    path.write_bytes(b"")
    return path


def ready(tmp_path: Path, **overrides) -> SpeechSettings:
    """Settings whose three paths are regular files, with `overrides` on top."""
    values = {
        "speech_encoder": a_file(tmp_path, "encoder.int8.onnx"),
        "speech_decoder": a_file(tmp_path, "decoder.int8.onnx"),
        "speech_tokens": a_file(tmp_path, "tokens.txt"),
    }
    return SpeechSettings(**(values | overrides))


def the_warnings(caplog) -> list[str]:
    """The transcriber's own lines, and nothing the test client wrote."""
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == LOGGER and record.levelno == logging.WARNING
    ]


# ---- state: what health says, read from the settings alone ----


def test_with_no_setting_speech_is_off_and_all_three_parts_are_missing():
    health = Transcriber(SpeechSettings()).state()

    assert health.state == "OFF"
    assert health.missing == ("encoder", "decoder", "tokens")
    assert health.language is None


def test_with_a_path_that_is_a_directory_speech_is_not_ready_and_the_parts_are_named_in_order(
    tmp_path,
):
    settings = SpeechSettings(
        speech_encoder=a_file(tmp_path, "encoder.int8.onnx"),
        speech_decoder=tmp_path,  # a directory, not a regular file
        # tokens left unset
    )

    health = Transcriber(settings).state()

    assert health.state == "NOT_READY"
    assert health.missing == ("decoder", "tokens")


def test_with_three_regular_files_speech_is_ready_and_names_nothing_missing(tmp_path):
    health = Transcriber(ready(tmp_path)).state()

    assert health.state == "READY"
    assert health.missing == ()
    assert health.language is None


def test_the_language_is_the_setting_when_it_fixes_one():
    health = Transcriber(SpeechSettings(speech_language="de")).state()

    assert health.language == "de"


def test_state_loads_nothing_and_raises_nothing(monkeypatch, tmp_path):
    monkeypatch.delitem(sys.modules, "sherpa_onnx", raising=False)
    factory = FakeFactory()
    transcribers = [
        Transcriber(SpeechSettings(), make=factory),
        Transcriber(SpeechSettings(speech_encoder=tmp_path), make=factory),
        Transcriber(ready(tmp_path), make=factory),
    ]

    for transcriber in transcribers:
        transcriber.state()

    assert "sherpa_onnx" not in sys.modules
    assert factory.calls == 0


# ---- transcribe: the order of the checks ----


def test_speech_off_raises_not_configured_before_the_wav_is_read(caplog):
    transcriber = Transcriber(SpeechSettings())

    with (
        caplog.at_level(logging.WARNING, logger=LOGGER),
        pytest.raises(SpeechError) as raised,
    ):
        asyncio.run(transcriber.transcribe(b"not a wav at all"))

    assert raised.value.code == "SPEECH_NOT_CONFIGURED"
    assert raised.value.cause == ""
    assert the_warnings(caplog) == [
        "speech.unavailable state=OFF missing=encoder,decoder,tokens"
    ]


def test_not_ready_raises_not_configured_and_names_the_parts(tmp_path, caplog):
    settings = SpeechSettings(
        speech_encoder=a_file(tmp_path, "encoder.int8.onnx"),
        speech_decoder=tmp_path,  # a directory, not a regular file
        # tokens left unset
    )
    transcriber = Transcriber(settings)

    with (
        caplog.at_level(logging.WARNING, logger=LOGGER),
        pytest.raises(SpeechError) as raised,
    ):
        asyncio.run(transcriber.transcribe(A_WAV))

    assert raised.value.code == "SPEECH_NOT_CONFIGURED"
    assert the_warnings(caplog) == [
        "speech.unavailable state=NOT_READY missing=decoder,tokens"
    ]


def test_a_bad_wav_rises_as_it_is_and_takes_no_lock(tmp_path):
    factory = FakeFactory()
    transcriber = Transcriber(ready(tmp_path), make=factory)

    with pytest.raises(BadWav):
        asyncio.run(transcriber.transcribe(b""))

    assert factory.calls == 0


# ---- transcribe: the ready path ----


def test_a_wav_of_the_contract_is_transcribed_and_the_text_is_cleaned(tmp_path):
    recognizer = FakeRecognizer(transcript="  the transcript\n")
    transcriber = Transcriber(ready(tmp_path), make=FakeFactory(recognizer))

    text = asyncio.run(transcriber.transcribe(A_WAV))

    assert text == "the transcript"
    assert recognizer.decodes == 1


def test_the_factory_is_called_once_however_many_requests(tmp_path):
    recognizer = FakeRecognizer()
    factory = FakeFactory(recognizer)
    transcriber = Transcriber(ready(tmp_path), make=factory)

    for _ in range(3):
        assert asyncio.run(transcriber.transcribe(A_WAV)) == "the transcript"

    assert factory.calls == 1
    assert recognizer.decodes == 3


# ---- transcribe: what the engine raises ----


def test_a_decode_that_raises_is_speech_failed_with_the_class_and_no_text(
    tmp_path, caplog
):
    recognizer = FakeRecognizer(error=RuntimeError("<a path> <a text>"))
    transcriber = Transcriber(ready(tmp_path), make=FakeFactory(recognizer))

    with (
        caplog.at_level(logging.WARNING, logger=LOGGER),
        pytest.raises(SpeechError) as raised,
    ):
        asyncio.run(transcriber.transcribe(A_WAV))

    assert raised.value.code == "SPEECH_FAILED"
    assert raised.value.cause == "RuntimeError"
    assert raised.value.message == "Speech recognition failed (RuntimeError)."
    assert the_warnings(caplog) == [
        "speech.failed code=SPEECH_FAILED cause=RuntimeError"
    ]
    written = "\n".join(record.getMessage() for record in caplog.records)
    assert "<a path>" not in written
    assert "<a text>" not in written


def test_a_load_that_raises_is_speech_failed_and_is_tried_again(tmp_path, caplog):
    factory = FakeFactory(error=RuntimeError("the file is not an export"))
    transcriber = Transcriber(ready(tmp_path), make=factory)

    with (
        caplog.at_level(logging.WARNING, logger=LOGGER),
        pytest.raises(SpeechError) as raised,
    ):
        asyncio.run(transcriber.transcribe(A_WAV))

    assert raised.value.code == "SPEECH_FAILED"
    assert raised.value.cause == "RuntimeError"

    factory.error = None
    assert asyncio.run(transcriber.transcribe(A_WAV)) == "the transcript"
    assert factory.calls == 2


def test_after_a_decode_failure_the_next_request_is_answered(tmp_path):
    recognizer = FakeRecognizer(error=RuntimeError("one"))
    factory = FakeFactory(recognizer)
    transcriber = Transcriber(ready(tmp_path), make=factory)

    with pytest.raises(SpeechError):
        asyncio.run(transcriber.transcribe(A_WAV))
    recognizer.error = None

    assert asyncio.run(transcriber.transcribe(A_WAV)) == "the transcript"
    assert factory.calls == 1  # the recognizer stayed loaded through the failure


# ---- transcribe: one at a time ----


def test_two_calls_at_once_run_one_after_the_other_and_both_are_answered(tmp_path):
    recognizer = BlockingRecognizer()
    factory = FakeFactory(recognizer)
    transcriber = Transcriber(ready(tmp_path), make=factory)

    async def both() -> tuple[str, str]:
        first = asyncio.create_task(transcriber.transcribe(A_WAV))
        await asyncio.to_thread(recognizer.started.wait, 10)
        second = asyncio.create_task(transcriber.transcribe(A_WAV))
        await asyncio.sleep(0.05)
        assert recognizer.decodes == 1  # the second's decode has not begun
        recognizer.release.set()
        return await asyncio.gather(first, second)

    first, second = asyncio.run(both())

    assert first == second == "the transcript"
    assert factory.calls == 1
    assert recognizer.timeline == ["start", "end", "start", "end"]
