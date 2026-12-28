"""Shared by the graph tests: the shell's cloud variables kept out, and the logging a test sets up put back as it was."""

import logging
import os

import pytest

from memory_of_you.graph import cloud_key
from memory_of_you.logging_setup import HANDLER_NAME

# The loggers setup_logging touches, each held at a level or cut off.
HELD = ("openai", "httpx", "httpcore", "httpx2", "httpcore2", "uvicorn.access", "mcp")
CUT_OFF = "graphiti_core"


@pytest.fixture(autouse=True)
def no_handler_left_behind():
    """`setup_logging` changes the process's logging, and each change is taken back after the test that caused it.

    It adds one handler to the root logger, which binds the stream it was born
    with: under pytest that stream is the test's capture buffer, which closes
    when the test ends, and a record reaching it afterwards is a logging
    error. It also sets the root's level, holds seven library loggers at
    WARNING and cuts Graphiti's off. The tests that set logging up therefore
    find the logging state as it was, whichever test ran before them.
    """
    root = logging.getLogger()
    root_level = root.level
    levels = {name: logging.getLogger(name).level for name in (*HELD, CUT_OFF)}
    propagates = {name: logging.getLogger(name).propagate for name in (*HELD, CUT_OFF)}
    yield
    for handler in [h for h in root.handlers if h.name == HANDLER_NAME]:
        root.removeHandler(handler)
    root.setLevel(root_level)
    for name in (*HELD, CUT_OFF):
        logger = logging.getLogger(name)
        logger.setLevel(levels[name])
        logger.propagate = propagates[name]


@pytest.fixture(autouse=True)
def no_cloud_variable_from_the_shell(monkeypatch):
    """No cloud setting leaks in from the shell, and the key reader's once-per-process warnings start over."""
    for name in list(os.environ):
        if name.startswith("MOY_CLOUD_LLM_"):
            monkeypatch.delenv(name)
    monkeypatch.setattr(cloud_key, "_warned_rules", set())
    monkeypatch.setattr(cloud_key, "_mode_warned", False)
