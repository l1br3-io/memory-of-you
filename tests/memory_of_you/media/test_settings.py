"""The media settings and the package's two errors (SPEC-telegram-media.md, Task 3): the three fields, their defaults, their range, each environment variable by name, and the four codes `MediaError` carries."""

from os import environ

import pytest
from pydantic import ValidationError

from memory_of_you.errors import MoyError
from memory_of_you.ingest.settings import IngestSettings
from memory_of_you.media import MEDIA_READER_VERSION, Left, MediaError
from memory_of_you.media.settings import MediaSettings
from memory_of_you.speech.settings import SpeechSettings


@pytest.fixture(autouse=True)
def no_moy_variables(monkeypatch):
    """No MOY_* variable leaks in from the shell."""
    for name in list(environ):
        if name.startswith("MOY_"):
            monkeypatch.delenv(name)


def test_the_three_media_fields_have_their_names_and_defaults(tmp_path):
    settings = MediaSettings(data_dir=tmp_path)

    assert settings.media_ffmpeg == "ffmpeg"
    assert settings.media_vision_model == ""
    assert settings.media_voice_max_seconds == 600


def test_the_media_fields_come_from_their_variables_by_name(tmp_path, monkeypatch):
    monkeypatch.setenv("MOY_MEDIA_FFMPEG", "/home/jpt/.local/bin/ffmpeg")
    monkeypatch.setenv("MOY_MEDIA_VISION_MODEL", "qwen3-vl:4b-instruct-q4_K_M")
    monkeypatch.setenv("MOY_MEDIA_VOICE_MAX_SECONDS", "120")

    settings = MediaSettings(data_dir=tmp_path)

    assert settings.media_ffmpeg == "/home/jpt/.local/bin/ffmpeg"
    assert settings.media_vision_model == "qwen3-vl:4b-instruct-q4_K_M"
    assert settings.media_voice_max_seconds == 120


@pytest.mark.parametrize("seconds", [0, -1])
def test_a_voice_cap_that_is_not_above_zero_is_refused_by_field_name(tmp_path, seconds):
    with pytest.raises(ValidationError) as raised:
        MediaSettings(data_dir=tmp_path, media_voice_max_seconds=seconds)

    assert "media_voice_max_seconds" in str(raised.value)


def test_a_voice_cap_of_one_second_passes(tmp_path):
    settings = MediaSettings(data_dir=tmp_path, media_voice_max_seconds=1)

    assert settings.media_voice_max_seconds == 1


def test_an_ingest_run_reads_the_media_variables_too(tmp_path, monkeypatch):
    monkeypatch.setenv("MOY_MEDIA_VOICE_MAX_SECONDS", "0")

    with pytest.raises(ValidationError) as raised:
        IngestSettings(data_dir=tmp_path)

    assert "media_voice_max_seconds" in str(raised.value)


def test_the_ingest_settings_hold_the_media_and_speech_fields_as_well(tmp_path):
    settings = IngestSettings(data_dir=tmp_path)

    assert isinstance(settings, MediaSettings)
    assert isinstance(settings, SpeechSettings)
    assert isinstance(settings, IngestSettings)
    assert {"media_ffmpeg", "media_vision_model", "media_voice_max_seconds"} <= set(
        IngestSettings.model_fields
    )
    assert {
        "speech_encoder",
        "speech_decoder",
        "speech_tokens",
        "speech_language",
        "speech_threads",
        "speech_max_bytes",
    } <= set(IngestSettings.model_fields)
    # Its fields of today are unchanged.
    assert settings.episode_max_messages == 20
    assert settings.files_max_bytes == 33_554_432
    assert settings.llm_model == "deepseek-r1:7b"


def test_the_version_is_the_string_the_contract_names():
    assert MEDIA_READER_VERSION == "1"


def test_a_media_error_is_a_moy_error_with_its_four_codes():
    error = MediaError(
        "MEDIA_DECODER_MISSING",
        "The decoder program is missing",
        "Set MOY_MEDIA_FFMPEG",
    )

    assert isinstance(error, MoyError)
    assert error.code == "MEDIA_DECODER_MISSING"
    assert error.message == "The decoder program is missing"
    assert error.hint == "Set MOY_MEDIA_FFMPEG"
    assert MediaError.__doc__ is not None
    for code in (
        "MEDIA_DECODER_MISSING",
        "MEDIA_ENGINE_FAILED",
        "MEDIA_CACHE_UNAVAILABLE",
        "MEDIA_ID_CLASH",
    ):
        assert code in MediaError.__doc__


def test_a_left_medium_carries_its_reason():
    left = Left("not there")

    assert isinstance(left, Exception)
    assert left.reason == "not there"
    assert str(left) == "not there"
