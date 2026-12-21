"""The api settings: where the built page is, how long health waits for Ollama, which hostnames may call, and how large a request body may be."""

from pathlib import Path

from pydantic import Field

from memory_of_you.ask.settings import AskSettings


class ApiSettings(AskSettings):
    web_dist: Path | None = Path("web/dist")  # None serves no page
    health_timeout_seconds: float = 2.0
    allowed_hosts: tuple[str, ...] = ("127.0.0.1", "localhost", "::1")
    # Twenty times the largest body a question can make. Above zero, because
    # zero would refuse every body and below zero is no size at all.
    max_body_bytes: int = Field(default=64 * 1024, gt=0)
