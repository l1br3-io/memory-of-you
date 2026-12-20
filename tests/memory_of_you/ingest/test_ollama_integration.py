"""Integration tests for memory_of_you.ingest through a real Ollama and a real graph: each skips, with a reason, when Ollama does not answer."""

import asyncio

from memory_of_you.graph import open_graph
from memory_of_you.ingest import IngestSettings, run_ingest
from tests.memory_of_you.ingest.test_runner import (
    FIRST,
    one_chat,
    planned_episodes,
    write_export,
)
from tests.memory_of_you.telegram_export import fixtures

# Three notes 25 hours apart, so three episodes, each named by a word of its own.
NOTES = ("alpha", "bravo", "charlie")


def test_through_a_real_ollama_three_episodes_are_stored_and_one_is_found_by_keyword(
    needs_ollama, tmp_path
):
    settings = IngestSettings(data_dir=tmp_path, ollama_url=needs_ollama.ollama_url)
    export_dir = write_export(
        tmp_path,
        one_chat(
            [
                fixtures.message(
                    number,
                    str(FIRST + number * 90_000),
                    "Anna",
                    "user7",
                    text=f"the {note} note about a musical instrument",
                )
                for number, note in enumerate(NOTES, start=1)
            ]
        ),
    )
    plans = planned_episodes(export_dir, settings)
    assert [plan.message_count for plan in plans] == [1, 1, 1]

    async def scenario():
        async with open_graph(settings) as graph:
            report = await run_ingest(export_dir, settings, graph=graph)
            return report, await graph.search_episodes(NOTES[1])

    report, found = asyncio.run(scenario())

    assert report.is_reconciled
    (hit,) = found
    assert (hit.uuid, hit.name, hit.content) == (
        plans[1].uuid,
        plans[1].name,
        plans[1].body,
    )
