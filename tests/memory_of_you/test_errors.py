"""Tests for memory_of_you.errors."""

from memory_of_you.errors import MoyError

CODE = "EXPORT_CHANGED"
MESSAGE = "The export changed since it was planned"
HINT = "Plan the export again"


def test_an_error_exposes_its_code_message_and_hint():
    error = MoyError(CODE, MESSAGE, HINT)

    assert error.code == CODE
    assert error.message == MESSAGE
    assert error.hint == HINT


def test_str_gives_the_message():
    assert str(MoyError(CODE, MESSAGE, HINT)) == MESSAGE


def test_the_hint_is_empty_by_default():
    assert MoyError(CODE, MESSAGE).hint == ""


def test_a_subclass_that_adds_a_field_keeps_the_three_attributes():
    class GraphError(MoyError):
        """Stands in for the graph module's error, which carries the cause's class name."""

        def __init__(self, code: str, message: str, hint: str, cause: str) -> None:
            super().__init__(code, message, hint)
            self.cause = cause

    error = GraphError(
        "GRAPH_OPEN_FAILED", "The graph could not be opened", HINT, "PermissionError"
    )

    assert error.code == "GRAPH_OPEN_FAILED"
    assert error.message == "The graph could not be opened"
    assert error.hint == HINT
    assert error.cause == "PermissionError"
