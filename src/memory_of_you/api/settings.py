"""The api settings: where the built page is, how long health waits for Ollama, which hostnames may call, which host the recipe was told, and how large a request body may be.

`ApiSettings` takes `TtsSettings` as a first base, where the speech module
gave it `SpeechSettings` as a second, so the settings a transcription and a
reading need are read beside the ones a question needs.
"""

from pathlib import Path

from pydantic import Field, field_validator

from memory_of_you.ask.settings import AskSettings
from memory_of_you.speech.settings import SpeechSettings
from memory_of_you.tts.settings import TtsSettings

# The bind that lets the owner's other devices in, and the four hosts `just
# serve` admits.
ANY_ADDRESS = "0.0.0.0"
SERVE_HOSTS = ("127.0.0.1", "localhost", "::1", ANY_ADDRESS)


class ApiSettings(TtsSettings, SpeechSettings, AskSettings):
    web_dist: Path | None = Path("web/dist")  # None serves no page
    health_timeout_seconds: float = 2.0
    allowed_hosts: tuple[str, ...] = ("127.0.0.1", "localhost", "::1")
    # Twenty times the largest body a question can make. Above zero, because
    # zero would refuse every body and below zero is no size at all.
    max_body_bytes: int = Field(default=64 * 1024, gt=0)
    # The host `just serve` was told, handed on as MOY_SERVE_HOST: under the
    # wildcard the door admits every address as `Host`.
    serve_host: str = "127.0.0.1"

    @field_validator("serve_host")
    @classmethod
    def _one_of_the_serve_hosts(cls, value: str) -> str:
        # Nothing is normalised: neither a case nor a space makes a listed host.
        if value not in SERVE_HOSTS:
            raise ValueError(f"must be one of {', '.join(SERVE_HOSTS)}")
        return value

    @property
    def any_address(self) -> bool:
        """Whether the bind is the wildcard, under which the door admits every address as `Host`."""
        return self.serve_host == ANY_ADDRESS
