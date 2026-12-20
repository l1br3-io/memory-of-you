"""Integration test for memory_of_you.ask through a real Ollama and a real graph: it skips, with a reason, when Ollama does not answer."""

import asyncio

from memory_of_you.ask import answer
from memory_of_you.ask.settings import AskSettings
from memory_of_you.graph import EpisodeInput, open_graph
from memory_of_you.ingest import IngestSettings, parse_body, plan_chat
from memory_of_you.telegram_export import Chat, ChatKind
from tests.memory_of_you.ask.test_engine import message

# Synthetic, like every episode the tests build.
NOTE = "Anna moved to Lisbon in March 2024."
QUESTION = "When did Anna move to Lisbon?"


def test_through_a_real_ollama_one_question_is_answered_with_a_citation_that_resolves(
    needs_ollama, tmp_path
):
    settings = AskSettings(data_dir=tmp_path, ollama_url=needs_ollama.ollama_url)
    chat = Chat(123, "Work group", ChatKind.PRIVATE_SUPERGROUP)
    (plan,) = plan_chat(chat, [message(1, NOTE, sender="Bea")], IngestSettings())
    episode = EpisodeInput(
        plan.uuid, plan.name, plan.body, plan.source_description, plan.reference_time
    )

    async def scenario():
        async with open_graph(settings) as graph:
            await graph.add_episode(episode)
            return await answer(QUESTION, graph, settings)

    result = asyncio.run(scenario())

    assert result.is_refused is False
    assert result.citations
    # Every citation is one line of the episode put in, word for word.
    lines = {
        (line.chat_id, line.message_id): line.text
        for line in parse_body(plan.body).lines
    }
    for citation in result.citations:
        assert citation.excerpt == lines[(citation.chat_id, citation.message_id)][:200]
