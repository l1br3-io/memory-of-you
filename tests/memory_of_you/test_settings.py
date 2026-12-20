"""Tests for memory_of_you.settings."""

import stat
from pathlib import Path

import pytest
from pydantic import ValidationError

from memory_of_you.settings import AppSettings, ensure_data_dir, get_settings

MOY_VARIABLES = ("MOY_DATA_DIR", "MOY_OLLAMA_URL", "MOY_LOG_LEVEL")


@pytest.fixture(autouse=True)
def no_moy_variables(monkeypatch):
    """No MOY_* variable and no cached settings leak in from the shell or an earlier test."""
    for name in MOY_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    get_settings.cache_clear()


def test_defaults_are_the_documented_values():
    settings = AppSettings()

    assert settings.data_dir == Path("data")
    assert settings.ollama_url == "http://127.0.0.1:11434"
    assert settings.log_level == "INFO"


def test_data_dir_comes_from_the_environment(monkeypatch):
    monkeypatch.setenv("MOY_DATA_DIR", "/tmp/x")

    assert AppSettings().data_dir == Path("/tmp/x")


def test_ollama_url_comes_from_the_environment(monkeypatch):
    monkeypatch.setenv("MOY_OLLAMA_URL", "http://192.0.2.10:11434")

    assert AppSettings().ollama_url == "http://192.0.2.10:11434"


def test_an_ollama_url_without_an_http_scheme_fails_naming_the_field(monkeypatch):
    monkeypatch.setenv("MOY_OLLAMA_URL", "not-a-url")

    with pytest.raises(ValidationError, match="ollama_url"):
        AppSettings()


def test_an_unknown_log_level_fails_naming_the_field(monkeypatch):
    monkeypatch.setenv("MOY_LOG_LEVEL", "VERBOSE")

    with pytest.raises(ValidationError, match="log_level"):
        AppSettings()


@pytest.mark.parametrize("level", ["DEBUG", "INFO", "WARNING", "ERROR"])
def test_each_documented_log_level_is_accepted(monkeypatch, level):
    monkeypatch.setenv("MOY_LOG_LEVEL", level)

    assert AppSettings().log_level == level


def test_a_dotenv_file_in_the_working_directory_changes_nothing(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("MOY_DATA_DIR=/from/the/env/file\n")

    assert AppSettings().data_dir == Path("data")


def test_get_settings_reads_the_environment_once(monkeypatch):
    monkeypatch.setenv("MOY_DATA_DIR", "/tmp/first")
    first = get_settings()
    monkeypatch.setenv("MOY_DATA_DIR", "/tmp/second")

    assert get_settings() is first
    assert get_settings().data_dir == Path("/tmp/first")


def test_ensure_data_dir_creates_the_directory_private_to_the_owner(
    monkeypatch, tmp_path
):
    data_dir = tmp_path / "data"
    monkeypatch.setenv("MOY_DATA_DIR", str(data_dir))

    created = ensure_data_dir(AppSettings())

    assert created == data_dir
    assert data_dir.is_dir()
    assert stat.S_IMODE(data_dir.stat().st_mode) == 0o700


def test_ensure_data_dir_is_safe_to_call_again(monkeypatch, tmp_path):
    data_dir = tmp_path / "data"
    monkeypatch.setenv("MOY_DATA_DIR", str(data_dir))
    ensure_data_dir(AppSettings())
    kept = data_dir / "kept.txt"
    kept.write_text("still here")

    created_again = ensure_data_dir(AppSettings())

    assert created_again == data_dir
    assert kept.read_text() == "still here"
