"""Settings: every value comes from the environment, never from a file."""

from functools import cache
from pathlib import Path
from typing import Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR"]


class AppSettings(BaseSettings):
    """The process-wide settings, each read from one MOY_* environment variable."""

    model_config = SettingsConfigDict(env_prefix="MOY_", env_file=None)

    data_dir: Path = Path("data")
    ollama_url: str = "http://127.0.0.1:11434"  # must start with http:// or https://
    log_level: LogLevel = "INFO"

    @field_validator("ollama_url")
    @classmethod
    def _ollama_url_has_an_http_scheme(cls, value: str) -> str:
        if not value.startswith(("http://", "https://")):
            raise ValueError("must start with http:// or https://")
        return value


@cache
def get_settings() -> AppSettings:
    """Return the settings, read from the environment once per process."""
    return AppSettings()


def ensure_data_dir(settings: AppSettings) -> Path:
    """Create the data directory, private to the owner, if it does not exist yet."""
    settings.data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    return settings.data_dir
