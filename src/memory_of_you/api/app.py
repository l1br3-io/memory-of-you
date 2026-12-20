"""The FastAPI app: its factory, its lifespan and its routes. `app` is what `just serve` imports."""

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import (
    AbstractAsyncContextManager,
    AsyncExitStack,
    asynccontextmanager,
)
from dataclasses import dataclass

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException

from memory_of_you import __version__
from memory_of_you.api.errors import (
    ErrorBoundary,
    invalid_request,
    not_found_or_wrong_method,
)
from memory_of_you.api.schemas import (
    AnswerRequest,
    HealthResponse,
    graph_state,
    ollama_health,
)
from memory_of_you.api.settings import ApiSettings
from memory_of_you.ask import Answer, AskSettings, answer
from memory_of_you.graph import (
    Graph,
    GraphError,
    GraphHealth,
    GraphSettings,
    open_graph,
)
from memory_of_you.guard import prepare_process
from memory_of_you.ollama import OllamaStatus, check_ollama
from memory_of_you.settings import AppSettings

LOGGER = logging.getLogger(__name__)

# What `create_app` takes in place of the real graph opener, engine and Ollama check.
type OpenGraph = Callable[[GraphSettings], AbstractAsyncContextManager[Graph]]
type Engine = Callable[[str, Graph, AskSettings], Awaitable[Answer]]
type Check = Callable[[AppSettings, Sequence[str]], OllamaStatus]


@dataclass(slots=True)
class _Running:
    """What the lifespan holds while the app runs: the graph, once it is open."""

    graph: Graph | None = None


def requested_models(settings: ApiSettings) -> tuple[str, ...]:
    """The models a question needs, each once: the graph's two, then the answer model when one is set."""
    wanted = [settings.llm_model, settings.embedding_model]
    if settings.answer_model is not None:
        wanted.append(settings.answer_model)
    return tuple(dict.fromkeys(wanted))


async def ollama_status(settings: ApiSettings, check: Check) -> OllamaStatus:
    """What Ollama serves now; a check not done within `health_timeout_seconds` counts as unreachable, every model missing."""
    models = requested_models(settings)
    try:
        async with asyncio.timeout(settings.health_timeout_seconds):
            return await run_in_threadpool(check, settings, models)
    except TimeoutError:
        return OllamaStatus(False, None, frozenset(), models)


async def graph_health(graph: Graph | None) -> GraphHealth | None:
    """The graph's own health report; None for a graph that did not open."""
    return None if graph is None else await graph.health()


def create_app(
    settings: ApiSettings | None = None,
    *,
    open_graph: OpenGraph = open_graph,
    engine: Engine = answer,
    check_ollama: Check = check_ollama,
) -> FastAPI:
    """Build the app on `settings`, with the graph opener, the engine and the Ollama check a caller brings or the real ones."""
    if settings is None:
        settings = ApiSettings()
    running = _Running()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        """Ready the process, then open the graph; one that cannot open leaves a server that starts and says so."""
        prepare_process(settings)
        stack = AsyncExitStack()
        try:
            running.graph = await stack.enter_async_context(open_graph(settings))
        except GraphError as error:
            LOGGER.warning("api.startup graph=%s", error.code)
        try:
            yield
        finally:
            await stack.aclose()

    app = FastAPI(
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        exception_handlers={
            HTTPException: not_found_or_wrong_method,
            RequestValidationError: invalid_request,
        },
    )
    app.add_middleware(ErrorBoundary)

    @app.get("/api/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        """Report each dependency as it is now, 200 whatever it says."""
        status = await ollama_status(settings, check_ollama)
        report = await graph_health(running.graph)
        ollama, graph = ollama_health(status), graph_state(report)
        ready = ollama.state == "REACHABLE" and graph.state == "READY"
        return HealthResponse(
            status="OK" if ready else "DEGRADED",
            version=__version__,
            ollama=ollama,
            graph=graph,
        )

    @app.post("/api/answers")
    async def answers(request: AnswerRequest):
        """Carry a validated question to the engine and return what it answers."""
        return await engine(request.question, running.graph, settings)

    return app


app = create_app()
