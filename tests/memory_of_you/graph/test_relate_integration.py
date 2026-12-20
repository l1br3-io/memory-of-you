"""Integration tests for memory_of_you.graph against the real embedded database: no model is called, and no test skips."""

import asyncio
from pathlib import Path

import pytest

from memory_of_you.graph import GraphError, GraphHealth, GraphSettings, open_graph

FILE = "file"
DIRECTORY = "directory"
NONE = "none"
MARKER = "personal-7f3a"


def form_on_disk(path: Path) -> str:
    """The storage form as the disk shows it."""
    if path.is_file():
        return FILE
    if path.is_dir():
        return DIRECTORY
    return NONE


@pytest.mark.parametrize(
    ("graph_path", "expected_form"),
    [
        (None, FILE),  # the default: graph.rl in the data directory
        ("store", DIRECTORY),  # a path without the suffix
    ],
)
def test_the_graph_opens_and_reports_the_form_the_disk_shows(
    tmp_path, graph_path, expected_form
):
    chosen = None if graph_path is None else tmp_path / graph_path
    settings = GraphSettings(data_dir=tmp_path, graph_path=chosen)
    path = settings.graph_file
    assert not path.exists()

    async def scenario():
        async with open_graph(settings) as graph:
            return await graph.health()

    health = asyncio.run(scenario())

    assert health == GraphHealth(True, expected_form)
    assert form_on_disk(path) == expected_form


def test_an_in_memory_graph_reports_that_nothing_is_stored(tmp_path):
    # Relate's own name for a database that lives in the process only.
    settings = GraphSettings(data_dir=tmp_path, graph_path=Path(":memory:"))

    async def scenario():
        async with open_graph(settings) as graph:
            return await graph.health()

    assert asyncio.run(scenario()) == GraphHealth(True, NONE)


def test_the_graph_is_closed_after_the_block(tmp_path):
    async def scenario():
        async with open_graph(GraphSettings(data_dir=tmp_path)) as graph:
            opened = await graph.health()
        return opened, await graph.health()

    opened, closed = asyncio.run(scenario())

    assert opened.is_open is True
    assert closed == GraphHealth(False, opened.storage_form)


def test_the_graph_is_closed_when_the_body_raises(tmp_path):
    async def scenario():
        with pytest.raises(ValueError, match="the body failed"):
            async with open_graph(GraphSettings(data_dir=tmp_path)) as graph:
                raise ValueError("the body failed")
        return await graph.health()

    assert asyncio.run(scenario()).is_open is False


def test_a_path_that_cannot_hold_a_database_fails_with_the_class_name_only(tmp_path):
    # A file stands where the database's directory should be; its name is the
    # marker that must not reach the error.
    blocker = tmp_path / MARKER
    blocker.write_text("not a directory")
    settings = GraphSettings(data_dir=tmp_path, graph_path=blocker / "graph.rl")

    async def scenario():
        with pytest.raises(GraphError) as caught:
            async with open_graph(settings):
                pass
        return caught.value

    error = asyncio.run(scenario())

    assert error.code == "GRAPH_OPEN_FAILED"
    assert error.message == f"Opening the graph failed ({error.cause})."
    assert error.cause.isidentifier()
    assert MARKER not in error.message
    assert MARKER not in error.hint
    # Nothing of the library's exception travels with ours, not even chained.
    assert error.__cause__ is None
    assert error.__context__ is None
