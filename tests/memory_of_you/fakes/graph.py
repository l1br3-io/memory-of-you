"""A fake graph for the tests of the modules that use one: `ingest` and `ask`."""

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass

from pydantic import BaseModel

from memory_of_you.graph import (
    EpisodeInput,
    EpisodeRecord,
    GraphError,
    GraphHealth,
    Retrieved,
)


@dataclass(frozen=True, slots=True)
class Completion:
    """One call of `complete_json`: what it was given."""

    messages: tuple[tuple[str, str], ...]
    response_model: type[BaseModel]
    model: str | None
    max_tokens: int


class FakeGraph:
    """The graph as `ingest` and `ask` use it, in memory. `calls` holds every episode it was given, in order, the ones that failed too."""

    def __init__(self) -> None:
        self.calls: list[EpisodeInput] = []
        # Every call for an episode with one of these uuids fails, as the real graph reports a failed write.
        self.failing: set[str] = set()
        # The call, counted from 1, that raises `raise_with` instead; cleared once it has fired.
        self.raise_at: int | None = None
        self.raise_with: BaseException = KeyboardInterrupt()
        self.storage_form = "file"
        # What `search` hands back, as ranked episode ids.
        self.found: tuple[str, ...] = ()
        # The episodes `get_episodes` knows, by uuid; one it does not hold is absent, as on the real graph.
        self.episodes: dict[str, EpisodeRecord] = {}
        # Every reply `complete_json` gives, in order: a model instance, or an exception to raise.
        self.replies: list[BaseModel | BaseException] = []
        # What `search`, `get_episodes` and `complete_json` were each given, in order.
        self.searches: list[str] = []
        self.reads: list[tuple[str, ...]] = []
        self.completions: list[Completion] = []
        # The methods, by name, that never return once called: a call that hangs.
        self.hangs: set[str] = set()
        # What a method raises instead of answering, by name.
        self.raises: dict[str, BaseException] = {}

    async def _held_up(self, name: str) -> None:
        """Wait forever when `name` hangs; raise what `name` was told to raise."""
        if name in self.hangs:
            await asyncio.Event().wait()
        if name in self.raises:
            raise self.raises[name]

    async def add_episode(self, episode: EpisodeInput) -> EpisodeRecord:
        self.calls.append(episode)
        if self.raise_at == len(self.calls):
            self.raise_at = None
            raise self.raise_with
        if episode.uuid in self.failing:
            raise GraphError(
                "GRAPH_WRITE_FAILED",
                "Writing an episode failed (RuntimeError).",
                "RuntimeError",
            )
        return EpisodeRecord(
            episode.uuid, episode.name, episode.body, episode.reference_time
        )

    async def search(self, query: str) -> Retrieved:
        self.searches.append(query)
        await self._held_up("search")
        return Retrieved(self.found, ())

    async def get_episodes(self, uuids: Sequence[str]) -> list[EpisodeRecord]:
        self.reads.append(tuple(uuids))
        await self._held_up("get_episodes")
        return [self.episodes[uuid] for uuid in uuids if uuid in self.episodes]

    async def complete_json(
        self,
        messages: Sequence[tuple[str, str]],
        response_model: type[BaseModel],
        *,
        model: str | None = None,
        max_tokens: int = 1024,
    ) -> BaseModel:
        self.completions.append(
            Completion(tuple(messages), response_model, model, max_tokens)
        )
        await self._held_up("complete_json")
        if not self.replies:
            raise RuntimeError("the fake graph has no reply left to give")
        reply = self.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        # The real one returns an instance checked against the model.
        assert isinstance(reply, response_model)
        return reply

    async def health(self) -> GraphHealth:
        return GraphHealth(is_open=True, storage_form=self.storage_form)
