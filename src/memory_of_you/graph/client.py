"""The one construction of a Graphiti object: every client bound to Ollama, telemetry off."""

import os

from graphiti_core import Graphiti
from graphiti_core.cross_encoder.openai_reranker_client import OpenAIRerankerClient
from graphiti_core.driver.driver import GraphDriver
from graphiti_core.embedder.openai import OpenAIEmbedder, OpenAIEmbedderConfig
from graphiti_core.llm_client import LLMConfig, LLMRuntime, LLMTransport
from graphiti_core.llm_client.openai_generic_client import OpenAIGenericClient
from openai import AsyncOpenAI

from memory_of_you.graph.settings import GraphSettings
from memory_of_you.guard import TELEMETRY_VARIABLE

# Ollama takes any text as the key; the OpenAI clients insist on one.
OLLAMA_KEY = "ollama"
# Graphiti's own limit is twenty operations at a time at each gather; the spec
# asks before any concurrency above one.
MAX_COROUTINES = 1


def build_graph(settings: GraphSettings, driver: GraphDriver) -> Graphiti:
    """Build a Graphiti on a ready driver, its LLM, embedder and reranker on one Ollama client.

    Opens no connection: the driver is ready, and the clients hold addresses only.
    """
    os.environ[TELEMETRY_VARIABLE] = "false"
    base_url = f"{settings.ollama_url}/v1"
    http = AsyncOpenAI(
        api_key=OLLAMA_KEY,
        base_url=base_url,
        timeout=settings.llm_timeout_seconds,
        max_retries=settings.llm_max_retries,
    )
    llm = OpenAIGenericClient(
        config=LLMConfig(
            api_key=OLLAMA_KEY, model=settings.llm_model, base_url=base_url
        ),
        client=http,
        structured_output_mode=settings.structured_output_mode,
    )
    return Graphiti(
        driver,
        llm_runtime=LLMRuntime(model=LLMTransport(llm).model(settings.llm_model)),
        embedder=OpenAIEmbedder(
            config=OpenAIEmbedderConfig(
                api_key=OLLAMA_KEY,
                base_url=base_url,
                embedding_model=settings.embedding_model,
                embedding_dim=settings.embedding_dim,
            ),
            client=http,
        ),
        cross_encoder=OpenAIRerankerClient(
            config=LLMConfig(
                api_key=OLLAMA_KEY, model=settings.llm_model, base_url=base_url
            ),
            client=http,
        ),
        max_coroutines=MAX_COROUTINES,
    )
