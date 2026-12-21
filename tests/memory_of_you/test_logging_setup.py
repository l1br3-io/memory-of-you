"""Tests for memory_of_you.logging_setup."""

import logging
import re

import pytest

from memory_of_you.logging_setup import setup_logging
from memory_of_you.settings import AppSettings

MARKER = "MARKER-personal-text-7b3e"
LIBRARY_LOGGERS = ("graphiti_core", "openai", "httpx", "httpcore", "httpx2")
HTTP_LOGGERS = ("openai", "httpx", "httpcore", "httpx2")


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


def test_a_warning_on_an_http_library_logger_still_reaches_the_root_handler(
    settings, recording
):
    setup_logging(settings)

    logging.getLogger("httpx").warning(MARKER)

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
