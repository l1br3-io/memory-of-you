"""Shared fixtures for every test directory."""

import httpx
import pytest

from memory_of_you.settings import AppSettings

# The reason names the variable and never the endpoint: a URL can carry
# credentials, and test output is not the place for them.
SKIP_REASON = (
    "Ollama does not answer within one second (start it, or point MOY_OLLAMA_URL at it)"
)


def ollama_answers(settings: AppSettings) -> bool:
    """Return whether Ollama answers the configured endpoint within one second.

    Any HTTP answer counts, whatever its status.
    """
    try:
        httpx.get(f"{settings.ollama_url}/api/version", timeout=1.0)
    except httpx.HTTPError:
        return False
    return True


@pytest.fixture
def needs_ollama() -> AppSettings:
    """Skip the test, with a reason, unless Ollama answers; yield the settings probed."""
    settings = AppSettings()
    if not ollama_answers(settings):
        pytest.skip(SKIP_REASON)
    return settings
