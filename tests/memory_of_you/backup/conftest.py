"""The backup tests' shared teardown: running a command sets logging up for the whole test process, and the handler it adds must not outlive the test that caused it."""

import logging

import pytest

from memory_of_you.logging_setup import HANDLER_NAME


@pytest.fixture(autouse=True)
def no_handler_left_behind():
    """`prepare_process` sets logging up once per process, and the handler binds the stream it was born with.

    Under pytest that stream is the first test's capture buffer, which closes
    when the test ends; a record reaching it afterwards is a logging error. The
    tests that ran a command therefore take the handler back off, and every
    test after them finds the logging state as it was.
    """
    yield
    root = logging.getLogger()
    for handler in [h for h in root.handlers if h.name == HANDLER_NAME]:
        root.removeHandler(handler)
