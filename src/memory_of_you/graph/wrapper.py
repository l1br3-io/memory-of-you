"""The graph as the rest of the project sees it. Graphiti stays behind this module."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from graphiti_core import Graphiti
from graphiti_core.driver.relate_driver import RelateDriver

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


class GraphError(MoyError):
    """A call into the graph failed. `cause` names the exception's class, never its text."""

    def __init__(self, code: str, message: str, cause: str, hint: str = "") -> None:
        super().__init__(code, message, hint)
        self.cause = cause


class Graph(Protocol):
    async def health(self) -> GraphHealth: ...

    async def close(self) -> None: ...


class EmbeddedGraph:
    """The graph on an embedded database, in front of a Graphiti object."""

    def __init__(
        self, graphiti: Graphiti, driver: RelateDriver, storage_form: str
    ) -> None:
        self._graphiti = graphiti
        self._driver = driver
        self._storage_form = storage_form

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
    graph = EmbeddedGraph(graphiti, driver, _storage_form(path))
    try:
        yield graph
    finally:
        await graphiti.close()
