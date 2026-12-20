"""A fake graph for the tests of the modules that use one: `ingest` now, `ask` later."""

from memory_of_you.graph import EpisodeInput, EpisodeRecord, GraphError, GraphHealth


class FakeGraph:
    """The graph as `ingest` uses it, in memory. `calls` holds every episode it was given, in order, the ones that failed too."""

    def __init__(self) -> None:
        self.calls: list[EpisodeInput] = []
        # Every call for an episode with one of these uuids fails, as the real graph reports a failed write.
        self.failing: set[str] = set()
        # The call, counted from 1, that raises `raise_with` instead; cleared once it has fired.
        self.raise_at: int | None = None
        self.raise_with: BaseException = KeyboardInterrupt()
        self.storage_form = "file"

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

    async def health(self) -> GraphHealth:
        return GraphHealth(is_open=True, storage_form=self.storage_form)
