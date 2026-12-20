"""Tests for memory_of_you.graph.wrapper against a scripted fake of the Graphiti object: every call is written down, and nothing needs Ollama unless its test says so."""

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from graphiti_core.graphiti import AddEpisodeResults
from graphiti_core.nodes import EpisodeType, EpisodicNode

from memory_of_you.graph import (
    EpisodeInput,
    EpisodeRecord,
    GraphError,
    GraphSettings,
    open_graph,
)
from memory_of_you.graph.wrapper import EmbeddedGraph

# Nothing listens on this loopback port, so a call that needed a model would
# fail instead of quietly reaching a running one.
NO_OLLAMA = "http://127.0.0.1:1"
MARKER = "the owner wrote something private"
SAVED_AT = datetime(2021, 4, 5, 9, 30, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class Call:
    name: str
    args: tuple
    kwargs: dict


class FakeGraphiti:
    """Stands in for the Graphiti object: writes down every call, and answers or fails as told."""

    def __init__(self) -> None:
        self.calls: list[Call] = []
        self.answers: dict[str, object] = {}
        self.failures: dict[str, Exception] = {}
        self.add_episode = self._method("add_episode")
        self.search = self._method("search")
        self.nodes = SimpleNamespace(
            episode=SimpleNamespace(get_by_uuids=self._method("get_by_uuids"))
        )
        self.llm_client = SimpleNamespace(
            generate_response=self._method("generate_response")
        )

    def _method(self, name: str):
        async def method(*args, **kwargs):
            self.calls.append(Call(name, args, kwargs))
            if name in self.failures:
                raise self.failures[name]
            return self.answers.get(name)

        return method


class FakeDriver:
    async def health_check(self) -> None:
        return None


EPISODE = EpisodeInput(
    uuid="0193b6c4-6f0a-7d3e-9c21-5e8f2a7b1c33",
    name="Dinner plan",
    body="Anna: shall we have pasta on Friday?",
    source_description="Telegram chat with Anna",
    reference_time=SAVED_AT,
)


def stored(**changes) -> AddEpisodeResults:
    """What Graphiti answers once it has stored the episode."""
    fields = {
        "uuid": EPISODE.uuid,
        "name": EPISODE.name,
        "group_id": "telegram",
        "source": EpisodeType.message,
        "content": EPISODE.body,
        "source_description": EPISODE.source_description,
        "valid_at": EPISODE.reference_time,
    }
    node = EpisodicNode(**{**fields, **changes})
    return AddEpisodeResults(
        episode=node,
        episodic_edges=[],
        nodes=[],
        edges=[],
        communities=[],
        community_edges=[],
    )


@pytest.fixture
def graph(tmp_path) -> tuple[EmbeddedGraph, FakeGraphiti]:
    settings = GraphSettings(data_dir=tmp_path, ollama_url=NO_OLLAMA)
    fake = FakeGraphiti()
    return EmbeddedGraph(fake, FakeDriver(), settings), fake


def test_add_episode_passes_the_episode_through_and_nothing_else(graph):
    wrapped, fake = graph
    fake.answers["add_episode"] = stored()

    record = asyncio.run(wrapped.add_episode(EPISODE))

    assert fake.calls == [
        Call(
            "add_episode",
            (),
            {
                "name": "Dinner plan",
                "episode_body": "Anna: shall we have pasta on Friday?",
                "source_description": "Telegram chat with Anna",
                "reference_time": SAVED_AT,
                "source": EpisodeType.message,
                "uuid": "0193b6c4-6f0a-7d3e-9c21-5e8f2a7b1c33",
                "group_id": "telegram",
            },
        )
    ]
    assert record == EpisodeRecord(
        "0193b6c4-6f0a-7d3e-9c21-5e8f2a7b1c33",
        "Dinner plan",
        "Anna: shall we have pasta on Friday?",
        SAVED_AT,
    )


def test_the_group_id_comes_from_the_settings(tmp_path):
    fake = FakeGraphiti()
    settings = GraphSettings(data_dir=tmp_path, ollama_url=NO_OLLAMA, group_id="work")
    wrapped = EmbeddedGraph(fake, FakeDriver(), settings)
    fake.answers["add_episode"] = stored()

    asyncio.run(wrapped.add_episode(EPISODE))

    assert fake.calls[0].kwargs["group_id"] == "work"


def test_the_record_is_what_graphiti_stored(graph):
    # The stored episode, not the input: the two differ here on purpose.
    wrapped, fake = graph
    later = datetime(2022, 1, 1, tzinfo=UTC)
    fake.answers["add_episode"] = stored(content="as stored", valid_at=later)

    record = asyncio.run(wrapped.add_episode(EPISODE))

    assert record == EpisodeRecord(EPISODE.uuid, "Dinner plan", "as stored", later)


def test_the_reference_time_reaches_graphiti_as_the_same_object(graph):
    wrapped, fake = graph
    fake.answers["add_episode"] = stored()

    asyncio.run(wrapped.add_episode(EPISODE))

    (call,) = fake.calls
    assert call.kwargs["reference_time"] is SAVED_AT
    assert SAVED_AT.tzinfo is not None
    assert SAVED_AT.utcoffset() == timedelta(0)


@pytest.mark.parametrize("exception", [RuntimeError, ValueError])
def test_a_failing_add_becomes_a_graph_error_with_the_class_name_only(graph, exception):
    wrapped, fake = graph
    fake.failures["add_episode"] = exception(f"extraction failed: {MARKER}")

    with pytest.raises(GraphError) as caught:
        asyncio.run(wrapped.add_episode(EPISODE))

    error = caught.value
    assert error.code == "GRAPH_WRITE_FAILED"
    assert error.cause == exception.__name__
    assert error.message == f"Writing an episode failed ({exception.__name__})."
    assert MARKER not in error.message
    assert MARKER not in error.hint
    # Nothing of the library's exception travels with ours, not even chained.
    assert error.__cause__ is None
    assert error.__context__ is None


def test_through_a_real_ollama_an_episode_is_stored_and_read_back(
    needs_ollama, tmp_path
):
    settings = GraphSettings(data_dir=tmp_path, ollama_url=needs_ollama.ollama_url)

    async def scenario():
        async with open_graph(settings) as graph:
            await graph.add_episode(EPISODE)
            return await graph.get_episodes([EPISODE.uuid])

    (record,) = asyncio.run(scenario())

    assert record.uuid == EPISODE.uuid
    assert record.content == EPISODE.body
