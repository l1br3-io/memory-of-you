"""Tests for GraphWithCloud and the real engine on it: search and reads go to the graph on this machine, the completion to the cloud, and a cloud reply is judged as a local one."""

import asyncio
import logging

import pytest

from memory_of_you.ask import Answer, AskTimeout, Citation, RefusalReason
from memory_of_you.ask.engine import REFUSAL_TEXT
from memory_of_you.ask.prompt import SYSTEM_TEXT, AnswerDraft, user_message
from memory_of_you.graph import GraphWithCloud
from memory_of_you.graph.cloud import CloudError
from memory_of_you.guard import current_admission
from tests.memory_of_you.ask.test_engine import (
    INVENTED,
    QUESTION,
    added_line,
    ask,
    at,
    draft,
    episodes_of,
    graph_holding,
    retrieved,
    settings_in,
)
from tests.memory_of_you.fakes.cloud import (
    READY,
    FakeCompleter,
    Hanging,
    completer,
    make_key,
)
from tests.memory_of_you.fakes.graph import FakeGraph

ENGINE_LOGGER = "memory_of_you.ask.engine"


def cloud_graph(*replies) -> tuple[GraphWithCloud, FakeGraph, FakeCompleter]:
    """The graph a cloud question goes to: one episode retrieved, and a completer that gives these replies in turn."""
    (work,) = episodes_of("one")
    graph = retrieved(graph_holding(work), work)
    cloud = FakeCompleter(replies)
    return GraphWithCloud(graph, cloud), graph, cloud


# ---- First test of the area: a reply that invents ----


@pytest.mark.parametrize(
    ("replies", "added"),
    [
        ([draft(INVENTED, (999, 1)), draft(INVENTED, (123, 77))], "cited no line"),
        ([draft("", (123, 1)), draft("   ", (123, 1))], "empty"),
    ],
    ids=["cites a line not in the evidence", "is supported and empty"],
)
def test_a_reply_that_invents_ends_as_the_engines_refusal(tmp_path, replies, added):
    asked, graph, cloud = cloud_graph(*replies)

    result = ask(QUESTION, asked, settings_in(tmp_path))

    assert result == Answer(
        True,
        REFUSAL_TEXT[RefusalReason.INVALID_MODEL_OUTPUT],
        (),
        RefusalReason.INVALID_MODEL_OUTPUT,
    )
    assert INVENTED not in result.text
    # The engine's one corrective ask went to the cloud too, over the same
    # evidence and question; the local model was asked nothing.
    first, second = cloud.completions
    assert added in added_line(second)
    assert second.messages[1] == first.messages[1]
    assert graph.completions == []


def test_an_unsupported_reply_is_not_in_history_and_its_text_is_discarded(tmp_path):
    asked, graph, cloud = cloud_graph(draft(INVENTED, (123, 1), supported=False))

    result = ask(QUESTION, asked, settings_in(tmp_path))

    assert result == Answer(
        True,
        REFUSAL_TEXT[RefusalReason.NOT_IN_HISTORY],
        (),
        RefusalReason.NOT_IN_HISTORY,
    )
    assert INVENTED not in result.text
    assert len(cloud.completions) == 1
    assert graph.completions == []


# ---- The answered path ----


def test_a_supported_reply_is_answered_with_its_citations_resolved_from_the_evidence(
    tmp_path,
):
    asked, _, _ = cloud_graph(draft("One.", (123, 1)))

    result = ask(QUESTION, asked, settings_in(tmp_path))

    assert result == Answer(
        False,
        "One.",
        (Citation(123, "Work group", 1, at(1), "Anna", "one"),),
        None,
    )


def test_search_and_reads_go_to_the_graph_and_only_the_completion_to_the_cloud(
    tmp_path,
):
    (work,) = episodes_of("one")
    graph = retrieved(graph_holding(work), work)
    cloud = FakeCompleter([draft("One.", (123, 1))])
    asked = GraphWithCloud(graph, cloud)
    settings = settings_in(tmp_path, answer_model="custom:2b", answer_max_tokens=77)

    ask(QUESTION, asked, settings)

    assert graph.searches == [QUESTION]
    assert len(graph.reads) == 1
    assert graph.reads[0] == (work.uuid,)
    assert graph.calls == []
    assert graph.completions == []
    (call,) = cloud.completions
    # The cloud model is shown what the local one is shown.
    assert call.messages == (
        ("system", SYSTEM_TEXT),
        ("user", user_message([work.content], QUESTION)),
    )
    assert call.response_model is AnswerDraft
    # The local model's name and the token limit reach the completer as they reach the graph.
    assert (call.model, call.max_tokens) == ("custom:2b", 77)
    assert cloud.states == 0


class Recording:
    """Stands in for the graph on this machine and records, by name, each call with what it was given."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple, dict]] = []

    def got(self, name: str, *args, **kwargs) -> str:
        self.calls.append((name, args, kwargs))
        return name

    async def add_episode(self, episode) -> str:
        return self.got("add_episode", episode)

    async def get_episodes(self, uuids) -> str:
        return self.got("get_episodes", uuids)

    async def search_episodes(self, query) -> str:
        return self.got("search_episodes", query)

    async def search_facts(self, query) -> str:
        return self.got("search_facts", query)

    async def search(self, query) -> str:
        return self.got("search", query)

    async def health(self) -> str:
        return self.got("health")

    async def close(self) -> str:
        return self.got("close")


def test_every_method_but_the_completion_is_the_wrapped_graphs_own():
    graph = Recording()
    cloud = FakeCompleter()
    asked = GraphWithCloud(graph, cloud)
    episode = object()

    async def everything() -> None:
        await asked.add_episode(episode)
        await asked.get_episodes(("a",))
        await asked.search_episodes("q")
        await asked.search_facts("q")
        await asked.search("q")
        await asked.health()
        await asked.close()

    asyncio.run(everything())
    # Each call reached the graph it wraps with what it was given, and none
    # reached the cloud.
    assert graph.calls == [
        ("add_episode", (episode,), {}),
        ("get_episodes", (("a",),), {}),
        ("search_episodes", ("q",), {}),
        ("search_facts", ("q",), {}),
        ("search", ("q",), {}),
        ("health", (), {}),
        ("close", (), {}),
    ]
    assert cloud.states == 0
    assert cloud.completions == []


def test_a_cloud_failure_passes_through_the_engine_unchanged_and_its_line_names_its_code(
    tmp_path, caplog
):
    caplog.set_level(logging.INFO)
    failure = CloudError("CLOUD_BUSY", "RateLimitError", 429)
    asked, graph, cloud = cloud_graph(failure)

    with pytest.raises(CloudError) as raised:
        ask(QUESTION, asked, settings_in(tmp_path))

    assert raised.value is failure
    assert len(cloud.completions) == 1
    assert graph.completions == []
    (record,) = [record for record in caplog.records if record.name == ENGINE_LOGGER]
    # The engine's line is as on the local path, with the cloud's code under `code`.
    event, *line = record.getMessage().split(" ")
    fields = dict(field.split("=", 1) for field in line)
    assert event == "ask.graph_error"
    assert fields["code"] == "CLOUD_BUSY"
    assert fields["asks"] == "1"


# ---- Out of time ----


def test_the_engines_bound_ends_a_provider_that_hangs_and_the_admission_is_closed_behind_it(
    tmp_path,
):
    make_key(tmp_path)
    hanging = Hanging(forever=True)
    built, _, _ = completer(tmp_path, transport=hanging.transport, **READY)
    (work,) = episodes_of("one")
    asked = GraphWithCloud(retrieved(graph_holding(work), work), built)

    with pytest.raises(AskTimeout):
        ask(QUESTION, asked, settings_in(tmp_path, answer_timeout_seconds=0.05))

    assert len(hanging.requests) == 1
    assert current_admission() is None
