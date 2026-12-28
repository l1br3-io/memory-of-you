"""Tests for memory_of_you.mcp.settings."""

import pytest
from pydantic import ValidationError

from memory_of_you.ask import AskSettings
from memory_of_you.mcp.settings import (
    SERVER_URL_SENTENCE,
    TIMEOUT_SENTENCE,
    McpSettings,
)

MOY_VARIABLES = (
    "MOY_DATA_DIR",
    "MOY_OLLAMA_URL",
    "MOY_LOG_LEVEL",
    "MOY_MCP_SERVER_URL",
    "MOY_MCP_REQUEST_TIMEOUT_SECONDS",
)

# The address of the running server, as the Contract's sentence spells it.
THE_ADDRESS = "http://127.0.0.1:8000"


@pytest.fixture(autouse=True)
def no_moy_variables(monkeypatch):
    """No MOY_* variable leaks in from the shell or an earlier test."""
    for name in MOY_VARIABLES:
        monkeypatch.delenv(name, raising=False)


def sentence_of(error: ValidationError) -> list[str]:
    """The messages of a refusal, as pydantic carries them."""
    return [failed["msg"] for failed in error.errors()]


def test_defaults_are_the_documented_values():
    settings = McpSettings()

    assert settings.server_url == THE_ADDRESS
    assert settings.request_timeout_seconds == 150.0


@pytest.mark.parametrize(
    "address",
    [
        "http://localhost",
        "http://localhost:8000",
        "http://127.0.0.1",
        "http://127.9.9.9:8000",
        "http://[::1]:8000",
        "http://[::ffff:127.0.0.1]:8000",
        "http://localhost:8000/",
    ],
)
def test_an_http_address_on_this_machine_is_accepted(monkeypatch, address):
    monkeypatch.setenv("MOY_MCP_SERVER_URL", address)

    assert McpSettings().server_url == address


@pytest.mark.parametrize(
    "address",
    [
        "https://127.0.0.1:8000",
        "http://example.com:8000",
        "http://localhost.example.com:8000",
        "http://127.0.0.1:8000/api",
        "http://127.0.0.1:8000/?q=1",
        "http://127.0.0.1:8000#top",
        "http://user@127.0.0.1:8000",
        "http://user:secret@127.0.0.1:8000",
        "http://192.168.1.2:8000",
        "http://0.0.0.0:8000",
        "http://[2001:db8::1]:8000",
    ],
)
def test_an_address_that_is_not_http_on_this_machine_is_refused_with_the_sentence(
    monkeypatch, address
):
    monkeypatch.setenv("MOY_MCP_SERVER_URL", address)

    with pytest.raises(ValidationError) as refused:
        McpSettings()

    assert [failed["loc"] for failed in refused.value.errors()] == [
        ("MOY_MCP_SERVER_URL",)
    ]
    assert sentence_of(refused.value) == [f"Value error, {SERVER_URL_SENTENCE}"]


@pytest.mark.parametrize(
    "address",
    [
        "",
        "127.0.0.1:8000",
        "http://",
        "http://127.0.0.1:99999",
        "http://127.0.0.1:abc",
        "http://127.0.0.1:8000?",
        "http://127.0.0.1:8000#",
        " http://127.0.0.1:8000",
        "http://127.0.0.1:8000 ",
        "http://127.0.0.1\\@example.com:8000",
        "http://localhost.:8000",
    ],
)
def test_nothing_else_passes_as_the_address(monkeypatch, address):
    monkeypatch.setenv("MOY_MCP_SERVER_URL", address)

    with pytest.raises(ValidationError) as refused:
        McpSettings()

    assert sentence_of(refused.value) == [f"Value error, {SERVER_URL_SENTENCE}"]


def test_the_refusal_carries_nothing_of_the_value(monkeypatch):
    monkeypatch.setenv("MOY_MCP_SERVER_URL", "http://user:SECRET-value@127.0.0.1:8000")

    with pytest.raises(ValidationError) as refused:
        McpSettings()

    assert all("SECRET-value" not in message for message in sentence_of(refused.value))


@pytest.mark.parametrize("seconds", ["0", "-1", "0.0", "nan", "abc", ""])
def test_a_timeout_that_is_not_above_zero_is_refused_with_the_sentence(
    monkeypatch, seconds
):
    monkeypatch.setenv("MOY_MCP_REQUEST_TIMEOUT_SECONDS", seconds)

    with pytest.raises(ValidationError) as refused:
        McpSettings()

    assert [failed["loc"] for failed in refused.value.errors()] == [
        ("MOY_MCP_REQUEST_TIMEOUT_SECONDS",)
    ]
    assert sentence_of(refused.value) == [f"Value error, {TIMEOUT_SENTENCE}"]


@pytest.mark.parametrize("seconds", ["1", "120.5", "1e3"])
def test_a_timeout_above_zero_is_accepted(monkeypatch, seconds):
    monkeypatch.setenv("MOY_MCP_REQUEST_TIMEOUT_SECONDS", seconds)

    assert McpSettings().request_timeout_seconds == float(seconds)


def test_the_variables_of_the_process_wide_prefix_are_not_read(monkeypatch):
    monkeypatch.setenv("MOY_SERVER_URL", "http://192.0.2.1:8000")
    monkeypatch.setenv("MOY_REQUEST_TIMEOUT_SECONDS", "1")

    settings = McpSettings()

    assert settings.server_url == THE_ADDRESS
    assert settings.request_timeout_seconds == 150.0


def test_the_timeout_default_is_above_the_engines_own():
    engine = AskSettings()

    assert engine.answer_timeout_seconds == 120.0
    assert McpSettings().request_timeout_seconds > engine.answer_timeout_seconds
