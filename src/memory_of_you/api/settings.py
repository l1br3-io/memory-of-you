"""The api settings: where the built page is, how long health waits for Ollama, and which hostnames may call."""

from pathlib import Path

from memory_of_you.ask.settings import AskSettings


class ApiSettings(AskSettings):
    web_dist: Path | None = Path("web/dist")  # None serves no page
    health_timeout_seconds: float = 2.0
    allowed_hosts: tuple[str, ...] = ("127.0.0.1", "localhost", "::1")
