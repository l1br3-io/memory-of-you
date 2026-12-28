"""The graph tests' shared teardown: a premise sets logging up for the whole test process, and the handler it adds must not outlive the test that caused it."""

import logging

import pytest

from memory_of_you.logging_setup import HANDLER_NAME


@pytest.fixture(autouse=True)
def no_handler_left_behind():
    """`setup_logging` adds its handler to the root logger and takes none away, and the handler binds the stream it was born with.

    Under pytest that stream is the test's capture buffer, which closes when
    the test ends; a record reaching it afterwards is a logging error. The
    tests that set logging up therefore take the handler back off, and every
    test after them finds the logging state as it was.
    """
    yield
    root = logging.getLogger()
    for handler in [h for h in root.handlers if h.name == HANDLER_NAME]:
        root.removeHandler(handler)
