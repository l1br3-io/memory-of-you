"""The graph as the rest of the project sees it. Graphiti stays behind this module."""

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol

from graphiti_core import Graphiti
from graphiti_core.driver.relate_driver import RelateDriver
from graphiti_core.nodes import EpisodicNode

from memory_of_you.errors import MoyError
from memory_of_you.graph.client import build_graph
from memory_of_you.graph.settings import GraphSettings

FILE = "file"
DIRECTORY = "directory"
NONE = "none"


@dataclass(frozen=True, slots=True)
class GraphHealth:
    is_open: bool
    storage_form: str  # "file", "directory" or "none"


@dataclass(frozen=True, slots=True)
class EpisodeRecord:
    uuid: str
    name: str
    content: str
    valid_at: datetime  # timezone-aware UTC


class GraphError(MoyError):
    """A call into the graph failed. `cause` names the exception's class, never its text."""

    def __init__(self, code: str, message: str, cause: str, hint: str = "") -> None:
        super().__init__(code, message, hint)
        self.cause = cause


class Graph(Protocol):
    async def get_episodes(self, uuids: Sequence[str]) -> list[EpisodeRecord]: ...

    async def search_episodes(self, query: str) -> list[EpisodeRecord]: ...

    async def health(self) -> GraphHealth: ...

    async def close(self) -> None: ...


class EmbeddedGraph:
    """The graph on an embedded database, in front of a Graphiti object."""

    def __init__(
        self, graphiti: Graphiti, driver: RelateDriver, settings: GraphSettings
    ) -> None:
        self._graphiti = graphiti
        self._driver = driver
        self._storage_form = _storage_form(settings.graph_file)
        self._group_id = settings.group_id
        self._episode_limit = settings.episode_limit

    async def get_episodes(self, uuids: Sequence[str]) -> list[EpisodeRecord]:
        """Return the episodes that exist, in the order asked; unknown uuids are absent."""
        asked = list(uuids)
        nodes = await self._graphiti.nodes.episode.get_by_uuids(asked, self._group_id)
        by_uuid = {node.uuid: _record(node) for node in nodes}
        return [by_uuid[uuid] for uuid in asked if uuid in by_uuid]

    async def search_episodes(self, query: str) -> list[EpisodeRecord]:
        """Find episodes by the words of their content, the best first, at most `episode_limit`."""
        results = await self._graphiti.search(
            query,
            group_ids=[self._group_id],
            scope="episodes",
            limit=self._episode_limit,
        )
        return [_record(node) for node in results.episodes]

    async def health(self) -> GraphHealth:
        """Report whether the database answers now, and the form it is stored in."""
        try:
            await self._driver.health_check()
        except Exception:  # noqa: BLE001
            # A report never raises: whatever went wrong, the graph is not open.
            return GraphHealth(False, self._storage_form)
        return GraphHealth(True, self._storage_form)

    async def close(self) -> None:
        await self._graphiti.close()


def _record(node: EpisodicNode) -> EpisodeRecord:
    return EpisodeRecord(node.uuid, node.name, node.content, node.valid_at)


def _storage_form(path: Path) -> str:
    if path.is_file():
        return FILE
    if path.is_dir():
        return DIRECTORY
    return NONE


@asynccontextmanager
async def open_graph(settings: GraphSettings) -> AsyncIterator[Graph]:
    """Open the graph on the configured path, yield it, and close it on exit.

    A missing directory on the way is created, private to the owner. A path
    that cannot hold a database raises `GraphError` with the code
    `GRAPH_OPEN_FAILED`.
    """
    path = settings.graph_file
    driver = RelateDriver(path)
    try:
        graphiti = build_graph(settings, driver)
        await graphiti.build_indices_and_constraints()
        failure = None
    except Exception as error:  # noqa: BLE001
        failure = GraphError(
            "GRAPH_OPEN_FAILED",
            f"Opening the graph failed ({type(error).__name__}).",
            type(error).__name__,
            "Check that this user can write where the graph lives, and that nothing else stands in its place.",
        )
        with suppress(Exception):
            await driver.close()
    # Raised outside the except block, so the library's exception is not chained
    # to ours and its text travels nowhere.
    if failure is not None:
        raise failure
    graph = EmbeddedGraph(graphiti, driver, settings)
    try:
        yield graph
    finally:
        await graphiti.close()
