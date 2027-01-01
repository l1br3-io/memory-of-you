"""The graph as the rest of the project sees it. Graphiti stays behind this module."""

from collections.abc import AsyncIterator, Awaitable, Sequence
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol

from graphiti_core import Graphiti
from graphiti_core.driver.relate_driver import RelateDriver
from graphiti_core.nodes import EpisodeType, EpisodicNode
from graphiti_core.prompts.models import Message
from pydantic import BaseModel, ValidationError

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
class EpisodeInput:
    uuid: str  # deterministic, computed by ingest
    name: str
    body: str
    source_description: str
    reference_time: datetime  # timezone-aware UTC
    # "conversation" or "document", as the source is; a conversation is stored
    # as a message episode, a document as a text one.
    form: str = "conversation"


@dataclass(frozen=True, slots=True)
class EpisodeRecord:
    uuid: str
    name: str
    content: str
    valid_at: datetime  # timezone-aware UTC


@dataclass(frozen=True, slots=True)
class Fact:
    fact: str
    valid_at: datetime | None
    invalid_at: datetime | None
    episode_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Retrieved:
    episode_ids: tuple[str, ...]  # ranked, no duplicates, at most episode_limit
    facts: tuple[Fact, ...]  # ranked, at most fact_limit


class GraphError(MoyError):
    """A call into the graph failed. `cause` names the exception's class, never its text."""

    def __init__(self, code: str, message: str, cause: str, hint: str = "") -> None:
        super().__init__(code, message, hint)
        self.cause = cause


class Graph(Protocol):
    async def add_episode(self, episode: EpisodeInput) -> EpisodeRecord: ...

    async def get_episodes(self, uuids: Sequence[str]) -> list[EpisodeRecord]: ...

    async def search_episodes(self, query: str) -> list[EpisodeRecord]: ...

    async def search_facts(self, query: str) -> tuple[Fact, ...]: ...

    async def search(self, query: str) -> Retrieved: ...

    async def complete_json(
        self,
        messages: Sequence[tuple[str, str]],
        response_model: type[BaseModel],
        *,
        model: str | None = None,
        max_tokens: int = 1024,
    ) -> BaseModel: ...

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
        self._fact_limit = settings.fact_limit

    async def add_episode(self, episode: EpisodeInput) -> EpisodeRecord:
        """Store an episode as ingest computed it, and return what Graphiti kept of it."""
        results = await _attempt(
            self._graphiti.add_episode(
                name=episode.name,
                episode_body=episode.body,
                source_description=episode.source_description,
                reference_time=episode.reference_time,
                source=_episode_type(episode.form),
                uuid=episode.uuid,
                group_id=self._group_id,
            ),
            "GRAPH_WRITE_FAILED",
            "Writing an episode",
        )
        return _record(results.episode)

    async def get_episodes(self, uuids: Sequence[str]) -> list[EpisodeRecord]:
        """Return the episodes that exist, in the order asked; unknown uuids are absent."""
        asked = list(uuids)
        nodes = await self._graphiti.nodes.episode.get_by_uuids(asked, self._group_id)
        by_uuid = {node.uuid: _record(node) for node in nodes}
        return [by_uuid[uuid] for uuid in asked if uuid in by_uuid]

    async def search_episodes(self, query: str) -> list[EpisodeRecord]:
        """Find episodes by the words of their content, the best first, at most `episode_limit`."""
        if _is_blank(query):
            return []
        results = await self._search(query, "episodes", self._episode_limit)
        return [_record(node) for node in results.episodes]

    async def search_facts(self, query: str) -> tuple[Fact, ...]:
        """Find facts by their meaning, the best first, at most `fact_limit`.

        The meaning comes from an embedding of the query, so this needs Ollama.
        """
        if _is_blank(query):
            return ()
        results = await self._search(query, "edges", self._fact_limit)
        return tuple(
            Fact(edge.fact, edge.valid_at, edge.invalid_at, tuple(edge.episodes))
            for edge in results.edges
        )

    async def search(self, query: str) -> Retrieved:
        """Find episodes by keyword, then the episodes behind the facts found by meaning."""
        episodes = await self.search_episodes(query)
        facts = await self.search_facts(query)
        ranked: dict[str, None] = {record.uuid: None for record in episodes}
        for fact in facts:
            for uuid in fact.episode_ids:
                ranked.setdefault(uuid, None)
        return Retrieved(tuple(ranked)[: self._episode_limit], tuple(facts))

    async def complete_json(
        self,
        messages: Sequence[tuple[str, str]],
        response_model: type[BaseModel],
        *,
        model: str | None = None,
        max_tokens: int = 1024,
    ) -> BaseModel:
        """Ask the model for one JSON object and return it checked against the model.

        The reply is model output, so only the fields of the model come out. A reply
        that is empty, is not JSON or does not fit the model raises
        `GRAPH_LLM_FAILED`.
        """
        # Graphiti rewrites the messages it is given, so each call gets fresh ones.
        sent = [Message(role=role, content=content) for role, content in messages]
        reply = await _attempt(
            self._graphiti.llm_client.generate_response(
                sent,
                response_model=response_model,
                max_tokens=max_tokens,
                model=model,
            ),
            "GRAPH_LLM_FAILED",
            "The JSON completion",
        )
        try:
            return response_model.model_validate(reply)
        except ValidationError as error:
            failure = _failure("GRAPH_LLM_FAILED", "The JSON completion", error)
        # Raised outside the except block, so the library's exception is not chained
        # to ours and its text travels nowhere.
        raise failure

    async def _search(self, query: str, scope: str, limit: int):
        """Run one scope of Graphiti's search with its default methods."""
        return await _attempt(
            self._graphiti.search(
                query, group_ids=[self._group_id], scope=scope, limit=limit
            ),
            "GRAPH_SEARCH_FAILED",
            "Searching the graph",
        )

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


def _episode_type(form: str) -> EpisodeType:
    """The Graphiti type a form is stored as: a conversation as a message episode, a document as a text one."""
    return EpisodeType.message if form == "conversation" else EpisodeType.text


async def _attempt[T](call: Awaitable[T], code: str, operation: str) -> T:
    """Await the call; a failure becomes the typed error for that operation."""
    try:
        return await call
    except Exception as error:  # noqa: BLE001
        failure = _failure(code, operation, error)
    # Raised outside the except block, so the library's exception is not chained
    # to ours and its text travels nowhere.
    raise failure


def _failure(code: str, operation: str, error: Exception, hint: str = "") -> GraphError:
    """The error for a failed operation, named by the exception's class and nothing else."""
    return GraphError(
        code,
        f"{operation} failed ({type(error).__name__}).",
        type(error).__name__,
        hint,
    )


def _is_blank(query: str) -> bool:
    return not query.strip()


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
        failure = _failure(
            "GRAPH_OPEN_FAILED",
            "Opening the graph",
            error,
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
