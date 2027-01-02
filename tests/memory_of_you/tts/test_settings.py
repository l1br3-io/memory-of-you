"""The settings of the reading: the four files of the voice and the four limits, each from one MOY_TTS_* variable, and the three bases of the api settings.

The package is the one part of the server the api is not to lean on, so a
test says no file under `src/memory_of_you/tts/` names it.
"""

from pathlib import Path
from typing import get_args

import pytest
from pydantic import ValidationError

from memory_of_you.api.settings import ApiSettings
from memory_of_you.ask.settings import AskSettings
from memory_of_you.settings import AppSettings
from memory_of_you.speech.settings import SpeechSettings
from memory_of_you.tts.settings import TtsHealth, TtsSettings, TtsState


def test_the_tts_settings_default_to_the_contract():
    settings = TtsSettings()

    assert settings.tts_model is None
    assert settings.tts_tokens is None
    assert settings.tts_lexicon is None
    assert settings.tts_rule_fsts is None
    assert settings.tts_speaker == 0
    assert settings.tts_threads == 4
    assert settings.tts_max_chars == 1000
    assert settings.tts_timeout_seconds == 60.0


def test_the_four_files_come_from_their_environment_variables(monkeypatch):
    monkeypatch.setenv("MOY_TTS_MODEL", "/voices/lessac.onnx")
    monkeypatch.setenv("MOY_TTS_TOKENS", "/voices/tokens.txt")
    monkeypatch.setenv("MOY_TTS_LEXICON", "/voices/lexicon.txt")
    monkeypatch.setenv("MOY_TTS_RULE_FSTS", "/voices/english_tn.fst")

    settings = TtsSettings()

    assert settings.tts_model == Path("/voices/lessac.onnx")
    assert settings.tts_tokens == Path("/voices/tokens.txt")
    assert settings.tts_lexicon == Path("/voices/lexicon.txt")
    assert settings.tts_rule_fsts == Path("/voices/english_tn.fst")


def test_a_relative_path_is_kept_relative_and_an_absolute_one_absolute(monkeypatch):
    monkeypatch.setenv("MOY_TTS_MODEL", "voices/lessac.onnx")
    monkeypatch.setenv("MOY_TTS_TOKENS", "/voices/tokens.txt")

    settings = TtsSettings()

    assert settings.tts_model == Path("voices/lessac.onnx")
    assert settings.tts_tokens == Path("/voices/tokens.txt")


def test_the_four_limits_come_from_their_environment_variables(monkeypatch):
    monkeypatch.setenv("MOY_TTS_SPEAKER", "2")
    monkeypatch.setenv("MOY_TTS_THREADS", "1")
    monkeypatch.setenv("MOY_TTS_MAX_CHARS", "500")
    monkeypatch.setenv("MOY_TTS_TIMEOUT_SECONDS", "5.5")

    settings = TtsSettings()

    assert settings.tts_speaker == 2
    assert settings.tts_threads == 1
    assert settings.tts_max_chars == 500
    assert settings.tts_timeout_seconds == 5.5


def test_a_speaker_below_zero_fails_naming_its_field(monkeypatch):
    monkeypatch.setenv("MOY_TTS_SPEAKER", "-1")

    # A voice that has no speaker -1 would start as if nothing were wrong and
    # fail at the first request instead.
    with pytest.raises(ValidationError, match="tts_speaker"):
        TtsSettings()


@pytest.mark.parametrize(
    "variable, field",
    [
        ("MOY_TTS_THREADS", "tts_threads"),
        ("MOY_TTS_MAX_CHARS", "tts_max_chars"),
        ("MOY_TTS_TIMEOUT_SECONDS", "tts_timeout_seconds"),
    ],
    ids=["threads", "max chars", "timeout"],
)
def test_a_limit_that_cannot_work_fails_naming_its_field(monkeypatch, variable, field):
    monkeypatch.setenv(variable, "0")

    # Zero threads is no computation, a limit of zero would refuse every
    # text, and a timeout of zero would end every worker before it answered;
    # each would start as if nothing were wrong.
    with pytest.raises(ValidationError, match=field):
        TtsSettings()


def test_the_state_is_one_of_the_four_and_the_health_carries_the_parts_missing():
    assert get_args(TtsState) == ("OFF", "NOT_READY", "READY", "FAILED")

    health = TtsHealth(state="OFF", missing=("model", "tokens", "lexicon"))
    assert health.state == "OFF"
    assert health.missing == ("model", "tokens", "lexicon")
    # Frozen: a health report is an answer, not a thing to be changed.
    with pytest.raises(AttributeError):
        health.state = "READY"  # type: ignore[misc]


def test_the_api_settings_take_the_tts_settings_as_a_third_base():
    assert issubclass(TtsSettings, AppSettings)
    assert ApiSettings.__bases__ == (TtsSettings, SpeechSettings, AskSettings)


def test_the_api_settings_read_the_settings_of_all_three_bases():
    settings = ApiSettings()
    # One field of each base, read on the one settings object.
    assert settings.tts_max_chars == 1000
    assert settings.speech_threads == 4
    assert settings.max_body_bytes == 64 * 1024


def test_no_file_of_the_package_names_the_api():
    package = Path(__file__).parents[3] / "src" / "memory_of_you" / "tts"
    assert package.is_dir()
    for file in sorted(package.glob("*.py")):
        assert "memory_of_you.api" not in file.read_text(encoding="utf-8"), file.name
