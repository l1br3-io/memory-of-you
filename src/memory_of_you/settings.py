"""Settings: every value comes from the environment, never from a file."""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class AppSettings(BaseSettings):
    """The process-wide settings, each read from one MOY_* environment variable."""

    model_config = SettingsConfigDict(env_prefix="MOY_")

    data_dir: Path = Path("data")
    ollama_url: str = "http://127.0.0.1:11434"
    log_level: str = "INFO"
