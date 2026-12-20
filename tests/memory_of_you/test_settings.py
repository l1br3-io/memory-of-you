"""Tests for memory_of_you.settings."""

from pathlib import Path

from memory_of_you.settings import AppSettings


def test_defaults_are_the_documented_values(monkeypatch):
    monkeypatch.delenv("MOY_DATA_DIR", raising=False)
    monkeypatch.delenv("MOY_OLLAMA_URL", raising=False)
    monkeypatch.delenv("MOY_LOG_LEVEL", raising=False)

    settings = AppSettings()

    assert settings.data_dir == Path("data")
    assert settings.ollama_url == "http://127.0.0.1:11434"
    assert settings.log_level == "INFO"
