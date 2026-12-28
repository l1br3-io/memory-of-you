"""Tests for memory_of_you.logging_setup."""

import copy
import logging
import logging.config
import re
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
import uvicorn.config

from memory_of_you.logging_setup import setup_logging
from memory_of_you.settings import AppSettings

MARKER = "MARKER-personal-text-7b3e"
LIBRARY_LOGGERS = (
    "graphiti_core",
    "openai",
    "httpx",
    "httpcore",
    "httpx2",
    "httpcore2",
    "uvicorn.access",
    "mcp",
)
# Each writes a line a request goes by; httpcore2 is the transport under httpx2.
HTTP_LOGGERS = (
    "openai",
    "httpx",
    "httpcore",
    "httpx2",
    "httpcore2",
    "uvicorn.access",
)
# Where httpcore2 traces each call, at DEBUG, on loggers of its own.
HTTPCORE2_LOGGERS = ("httpcore2.http11", "httpcore2.http2", "httpcore2.connection")
UVICORN_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access")
# Where the MCP SDK writes its own line for a failed tool call, with the
# error's text: on the server's side of a connection.
SDK_LOGGERS = ("mcp", "mcp.server.mcpserver.server", "mcp.shared.session")


class RecordingHandler(logging.Handler):
    """Collects the records that reach it, so a test can assert on what arrived."""

    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


@pytest.fixture(autouse=True)
def restore_logging():
    """Put the process's logging back as it was once a test has changed it."""
    root = logging.getLogger()
    handlers_before = root.handlers[:]
    level_before = root.level
    levels_before = {name: logging.getLogger(name).level for name in LIBRARY_LOGGERS}
    propagate_before = {
        name: logging.getLogger(name).propagate for name in LIBRARY_LOGGERS
    }
    yield
    for handler in root.handlers[:]:
        if handler not in handlers_before:
            root.removeHandler(handler)
    root.setLevel(level_before)
    for name in LIBRARY_LOGGERS:
        logging.getLogger(name).setLevel(levels_before[name])
        logging.getLogger(name).propagate = propagate_before[name]


@pytest.fixture
def settings(monkeypatch):
    monkeypatch.delenv("MOY_LOG_LEVEL", raising=False)
    return AppSettings()


@pytest.fixture
def recording():
    handler = RecordingHandler()
    logging.getLogger().addHandler(handler)
    return handler


@contextmanager
def as_uvicorn_starts_a_server() -> Iterator[None]:
    """Logging as uvicorn 0.58.0 leaves it when it starts a server: its access logger at INFO, with a handler of its own to stdout; put back on exit.

    A server configures logging before the app's lifespan runs
    `setup_logging`, so a test enters this first. A context manager and not
    a fixture: a handler made while pytest sets a test up writes to a stream
    pytest has closed by the time the test runs.
    """
    loggers = [logging.getLogger(name) for name in UVICORN_LOGGERS]
    before = [
        (logger.handlers[:], logger.level, logger.propagate) for logger in loggers
    ]
    logging.config.dictConfig(copy.deepcopy(uvicorn.config.LOGGING_CONFIG))
    try:
        yield
    finally:
        for logger, (handlers, level, propagate) in zip(loggers, before):
            logger.handlers[:] = handlers
            logger.setLevel(level)
            logger.propagate = propagate


def test_a_record_on_a_graphiti_logger_never_reaches_the_root_handler(
    settings, recording
):
    setup_logging(settings)

    logging.getLogger("graphiti_core.x").error(MARKER)

    assert recording.records == []


def test_a_graphiti_record_reaches_no_console_at_all(settings, capsys):
    setup_logging(settings)

    logging.getLogger("graphiti_core.x").error(MARKER)

    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("name", HTTP_LOGGERS)
def test_an_info_record_on_an_http_library_logger_does_not_reach_the_root_handler(
    name, settings, recording
):
    setup_logging(settings)

    logging.getLogger(name).info(MARKER)

    assert recording.records == []


@pytest.mark.parametrize("name", HTTPCORE2_LOGGERS)
def test_a_trace_line_of_the_transport_under_httpx2_stays_out_even_at_debug(
    name, recording
):
    setup_logging(AppSettings(log_level="DEBUG"))

    # The shape of the line httpcore2 writes for each call: the method, the
    # response's status and headers. Nothing of a body, but a line per call.
    logging.getLogger(name).debug(
        "receive_response_headers.complete return_value=(b'HTTP/1.1', 200, b'OK', [])"
    )

    assert recording.records == []


def test_a_warning_on_an_http_library_logger_still_reaches_the_root_handler(
    settings, recording
):
    setup_logging(settings)

    logging.getLogger("httpx").warning(MARKER)

    assert [record.getMessage() for record in recording.records] == [MARKER]


@pytest.mark.parametrize("name", SDK_LOGGERS)
def test_the_sdks_line_for_a_failed_tool_stays_out_even_at_debug(name, recording):
    setup_logging(AppSettings(log_level="DEBUG"))

    logging.getLogger(name).info(
        "Tool 'ask' failed: 'Error executing tool ask: %s'", MARKER
    )

    assert recording.records == []


def test_a_warning_on_the_sdk_logger_still_reaches_the_root_handler(
    settings, recording
):
    setup_logging(settings)

    logging.getLogger("mcp.server.mcpserver.server").warning(MARKER)

    assert [record.getMessage() for record in recording.records] == [MARKER]


def test_our_own_info_record_reaches_the_console_as_one_line(settings, capsys):
    setup_logging(settings)

    logging.getLogger("memory_of_you.x").info("hello")

    written = capsys.readouterr().err
    assert re.fullmatch(
        r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3} INFO memory_of_you.x hello\n",
        written,
    )


def test_no_handler_writes_a_file_and_a_second_call_adds_none(settings):
    before = logging.getLogger().handlers[:]
    setup_logging(settings)
    added = [h for h in logging.getLogger().handlers if h not in before]

    setup_logging(settings)

    assert len(added) == 1
    assert not isinstance(added[0], logging.FileHandler)
    assert logging.getLogger().handlers == before + added


def test_uvicorns_access_line_does_not_reach_the_console(settings, capsys):
    with as_uvicorn_starts_a_server():
        setup_logging(settings)

        # The line uvicorn writes for a request that carries a query.
        logging.getLogger("uvicorn.access").info(
            '%s - "%s %s HTTP/%s" %d',
            "127.0.0.1:50000",
            "GET",
            f"/api/nope?question={MARKER}",
            "1.1",
            200,
        )

    assert capsys.readouterr() == ("", "")  # uvicorn's access line goes to stdout
