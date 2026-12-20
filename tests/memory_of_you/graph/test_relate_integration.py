"""Integration tests for memory_of_you.graph against the real embedded database: no model is called, and no test skips."""

import asyncio
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from graphiti_core.driver.relate_driver import RelateDriver
from graphiti_core.nodes import EpisodicNode

from memory_of_you.graph import (
    EpisodeRecord,
    GraphError,
    GraphHealth,
    GraphSettings,
    open_graph,
)
from memory_of_you.graph.client import build_graph

# Nothing listens on this loopback port. Every graph here is built on it, so a
# call that needed a model would fail instead of quietly reaching a running one.
NO_OLLAMA = "http://127.0.0.1:1"
GROUP = "telegram"
SAVED_AT = datetime(2021, 4, 5, 9, 30, tzinfo=UTC)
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


def episode(uuid: str, content: str, valid_at: datetime = SAVED_AT) -> EpisodicNode:
    return EpisodicNode(
        uuid=uuid,
        name=f"episode {uuid}",
        group_id=GROUP,
        source="message",
        content=content,
        source_description="a test",
        valid_at=valid_at,
    )


def seed(settings: GraphSettings, *episodes: EpisodicNode) -> None:
    """Save episodes through Graphiti's own namespace, which calls no model."""

    async def scenario():
        driver = RelateDriver(settings.graph_file)
        graphiti = build_graph(settings, driver)
        try:
            for node in episodes:
                await graphiti.nodes.episode.save(node)
        finally:
            await graphiti.close()

    asyncio.run(scenario())


def stored_at(tmp_path: Path, **overrides) -> GraphSettings:
    return GraphSettings(data_dir=tmp_path, ollama_url=NO_OLLAMA, **overrides)


def test_saved_episodes_are_read_back_in_the_order_asked(tmp_path):
    settings = stored_at(tmp_path)
    seed(
        settings,
        episode("one", "first body"),
        episode("two", "second body"),
        episode("three", "third body"),
    )

    async def scenario():
        async with open_graph(settings) as graph:
            return await graph.get_episodes(["three", "missing", "one"])

    assert asyncio.run(scenario()) == [
        EpisodeRecord("three", "episode three", "third body", SAVED_AT),
        EpisodeRecord("one", "episode one", "first body", SAVED_AT),
    ]


def test_nothing_asked_for_is_nothing_read(tmp_path):
    settings = stored_at(tmp_path)
    seed(settings, episode("one", "first body"))

    async def scenario():
        async with open_graph(settings) as graph:
            return await graph.get_episodes([])

    assert asyncio.run(scenario()) == []


def test_a_time_in_another_zone_is_read_back_as_the_same_instant_in_utc(tmp_path):
    two_hours_ahead = timezone(timedelta(hours=2))
    saved = datetime(2021, 4, 5, 11, 30, tzinfo=two_hours_ahead)
    settings = stored_at(tmp_path)
    seed(settings, episode("zoned", "body", valid_at=saved))

    async def scenario():
        async with open_graph(settings) as graph:
            return await graph.get_episodes(["zoned"])

    (record,) = asyncio.run(scenario())

    assert record.valid_at.utcoffset() == timedelta(0)
    assert record.valid_at == saved


def test_an_episode_is_found_by_a_word_of_its_content(tmp_path):
    settings = stored_at(tmp_path)
    seed(
        settings,
        episode("market", "bought apples at the market"),
        episode("orchard", "the orchard grows apples and pears"),
        episode("harbour", "fishing boats left the harbour"),
    )

    async def scenario():
        async with open_graph(settings) as graph:
            return await graph.search_episodes("apples")

    found = asyncio.run(scenario())

    assert sorted(record.uuid for record in found) == ["market", "orchard"]
    assert all(record.content for record in found)


def test_a_word_no_episode_holds_finds_nothing(tmp_path):
    settings = stored_at(tmp_path)
    seed(settings, episode("market", "bought apples at the market"))

    async def scenario():
        async with open_graph(settings) as graph:
            return await graph.search_episodes("avocado")

    assert asyncio.run(scenario()) == []


def test_search_returns_at_most_the_episode_limit(tmp_path):
    settings = stored_at(tmp_path, episode_limit=3)
    seed(settings, *(episode(f"e{n}", f"apples {n}") for n in range(5)))

    async def scenario():
        async with open_graph(settings) as graph:
            return await graph.search_episodes("apples")

    found = asyncio.run(scenario())

    assert len(found) == 3
    assert {record.uuid for record in found} <= {f"e{n}" for n in range(5)}


def test_an_episode_is_still_found_after_a_close_and_a_reopen(tmp_path):
    settings = stored_at(tmp_path)
    seed(settings, episode("kept", "the parrot remembers apples"))

    async def first_open():
        async with open_graph(settings) as graph:
            return await graph.get_episodes(["kept"])

    async def second_open():
        async with open_graph(settings) as graph:
            return await graph.search_episodes("parrot")

    assert [record.uuid for record in asyncio.run(first_open())] == ["kept"]
    assert [record.uuid for record in asyncio.run(second_open())] == ["kept"]
