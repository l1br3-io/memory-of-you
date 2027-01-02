"""The FastAPI app: its factory, its lifespan and its routes. `app` is what `just serve` imports."""

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import (
    AbstractAsyncContextManager,
    AsyncExitStack,
    asynccontextmanager,
)
from dataclasses import dataclass, field

from fastapi import APIRouter, Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException

from memory_of_you import __version__
from memory_of_you.api.errors import (
    ANSWER_TIMEOUT_MESSAGE,
    GRAPH_UNAVAILABLE_MESSAGE,
    INVALID_TICKET_MESSAGE,
    TTS_FAILED_MESSAGE,
    TTS_NOT_CONFIGURED_MESSAGE,
    UNSUPPORTED_MEDIA_TYPE_MESSAGE,
    VALIDATION_ERROR_MESSAGE,
    WAV_ONLY_MESSAGE,
    ApiError,
    ErrorBoundary,
    cloud_failure,
    invalid_request,
    raised_by_framework,
    raised_by_us,
    sorted_by_ollama,
    speech_error,
)
from memory_of_you.api.frontend import BUILD_COMMAND, mount_built_page
from memory_of_you.api.middleware import (
    CHALLENGE,
    TRANSCRIPTIONS_PATH,
    Hardening,
)
from memory_of_you.api.schemas import (
    Answered,
    AnswerRequest,
    HealthResponse,
    ModelInfo,
    Refused,
    SpeechRequest,
    TicketIssued,
    TokenGranted,
    TokenRequest,
    Transcribed,
    answered,
    cloud_state,
    graph_state,
    ollama_health,
    refused,
    speech_state,
    tts_state,
)
from memory_of_you.api.settings import ANY_ADDRESS, ApiSettings
from memory_of_you.api.tickets import TicketStore
from memory_of_you.api.token import ensure_token
from memory_of_you.ask import Answer, AskSettings, AskTimeout, answer
from memory_of_you.graph import (
    CloudCompleter,
    CloudError,
    Graph,
    GraphError,
    GraphHealth,
    GraphSettings,
    GraphWithCloud,
    open_graph,
)
from memory_of_you.graph.cloud import CloudHealth, CloudSettings
from memory_of_you.guard import prepare_process
from memory_of_you.ollama import OllamaStatus, check_ollama
from memory_of_you.settings import AppSettings, ensure_data_dir
from memory_of_you.speech import RecognizerFactory, SpeechError, Transcriber, whisper
from memory_of_you.speech.audio import BadWav
from memory_of_you.tts.synthesizer import Synthesizer, TtsError

LOGGER = logging.getLogger(__name__)

# Set once a NOT_READY cloud has been warned of in this process.
_not_ready_warned = False

# What `create_app` takes in place of the real graph opener, engine and Ollama check.
type OpenGraph = Callable[[GraphSettings], AbstractAsyncContextManager[Graph]]
type Engine = Callable[[str, Graph, AskSettings], Awaitable[Answer]]
type Check = Callable[[AppSettings, Sequence[str]], OllamaStatus]


@dataclass(slots=True)
class _Running:
    """What the lifespan holds while the app runs: the caller token, the graph once it is open, and the lock that keeps answers one at a time.

    The lock belongs to the loop that serves the app, so one app is served on one loop.
    """

    token: str | None = None  # None until start-up has read the token file
    graph: Graph | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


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


def warn_cloud_not_ready(health: CloudHealth, event: str) -> None:
    """Warn once per process that the cloud is not ready, in the line `api.<event>`: what is missing, and no value of any setting."""
    global _not_ready_warned
    if _not_ready_warned:
        return
    _not_ready_warned = True
    LOGGER.warning("api.%s cloud=NOT_READY missing=%s", event, ",".join(health.missing))


async def ask(
    question: str,
    running: _Running,
    settings: ApiSettings,
    engine: Engine,
    check: Check,
    cloud: CloudCompleter,
    use_cloud: bool,
) -> tuple[Answer, ModelInfo]:
    """Put one question to the engine, one at a time, and say which model answered it.

    A tick on the question sends its one completion to the cloud model: the
    engine is given the graph wrapped for that, and only once the completer
    says it is ready. A failure the engine names comes back as the `ApiError`
    that says which: a timeout, a cloud failure as its own, or a graph failure
    sorted by what Ollama serves now.
    """
    if running.graph is None:
        raise ApiError(503, "GRAPH_UNAVAILABLE", GRAPH_UNAVAILABLE_MESSAGE)
    graph: Graph = running.graph
    model = ModelInfo(kind="local", name=settings.answer_model or settings.llm_model)
    if use_cloud:
        health = cloud.state()
        if health.state != "READY" or health.model is None:
            warn_cloud_not_ready(health, "cloud_not_ready")
            raise cloud_failure(CloudError("CLOUD_NOT_CONFIGURED")) from None
        graph = GraphWithCloud(running.graph, cloud)
        model = ModelInfo(kind="cloud", name=health.model)
    try:
        async with running.lock:
            return await engine(question, graph, settings), model
    except AskTimeout:
        raise ApiError(504, "ANSWER_TIMEOUT", ANSWER_TIMEOUT_MESSAGE) from None
    except CloudError as error:
        raise cloud_failure(error) from None
    except GraphError:
        raise sorted_by_ollama(await ollama_status(settings, check)) from None


def json_only(request: Request) -> None:
    """Refuse a body that was not sent as JSON, before the route runs.

    A page on another origin can send `text/plain`, a form or a file, and none
    of those is JSON.
    """
    media_type = request.headers.get("content-type", "").split(";")[0]
    if media_type.strip().lower() != "application/json":
        raise ApiError(415, "UNSUPPORTED_MEDIA_TYPE", UNSUPPORTED_MEDIA_TYPE_MESSAGE)


def wav_only(request: Request) -> None:
    """Refuse a body that was not sent as WAV audio, before the route runs.

    The one exception to the rule that every body is JSON, and as protected
    as that rule makes the others: by the fetch standard a page on another
    origin sends neither `audio/wav` nor the caller token unchecked, and the
    server answers no CORS header.
    """
    media_type = request.headers.get("content-type", "").split(";")[0]
    if media_type.strip().lower() != "audio/wav":
        raise ApiError(415, "UNSUPPORTED_MEDIA_TYPE", WAV_ONLY_MESSAGE)


def no_store(response: Response) -> None:
    """Tell the browser to keep no copy of what an API route answered: an answer is the owner's history."""
    response.headers["Cache-Control"] = "no-store"


def tts_error(error: TtsError) -> ApiError:
    """A reading that cannot run or failed, as its own 503: the code of the failure and the fixed message that says the log has the why, and neither the cause nor anything of the text or the audio."""
    message = (
        TTS_NOT_CONFIGURED_MESSAGE
        if error.code == "TTS_NOT_CONFIGURED"
        else TTS_FAILED_MESSAGE
    )
    return ApiError(503, error.code, message)


def create_app(
    settings: ApiSettings | None = None,
    *,
    open_graph: OpenGraph = open_graph,
    engine: Engine = answer,
    check_ollama: Check = check_ollama,
    cloud: CloudCompleter | None = None,
    recognizer: RecognizerFactory = whisper,
    synthesizer: Synthesizer | None = None,
) -> FastAPI:
    """Build the app on `settings`, with the graph opener, the engine, the Ollama check, the cloud completer, the recognizer factory and the synthesizer a caller brings or the real ones.

    The completer left out is the real one on the process's settings: off
    until its two settings and a key file are in place. Building it reads no
    key file and looks up no name. The transcriber is built here and loads
    nothing: its recognizer is built on the first transcription, in a
    thread, from the three files the speech settings name. The synthesizer
    left out is the real one on the settings: it starts its worker on the
    first reading, and nothing before it.
    """
    if settings is None:
        settings = ApiSettings()
    if cloud is None:
        cloud = CloudCompleter(CloudSettings(data_dir=settings.data_dir))
    transcriber = Transcriber(settings, make=recognizer)
    if synthesizer is None:
        synthesizer = Synthesizer(settings)
    running = _Running()
    # Read by the lifespan at start-up, after the app is built and the page
    # is looked for, at the end of this function.
    page_served = False

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        """Ready the process, then its data directory and the caller token, then open the graph; one that cannot open leaves a server that starts and says so.

        A token file that cannot be made, or that holds no token, stops the
        start here, before the graph opens: the server does not serve.
        """
        prepare_process(settings)
        if settings.any_address:
            # Said at every start under the wildcard bind, before anything of
            # the data directory is touched: nothing encrypts what travels to
            # the devices. A fixed text, naming no setting and no address.
            LOGGER.warning(
                "api.startup serve=%s: other devices reach this server, unencrypted",
                ANY_ADDRESS,
            )
        ensure_data_dir(settings)
        running.token = ensure_token(settings.data_dir)
        if settings.web_dist is not None and not page_served:
            LOGGER.warning('api.startup page=missing build="%s"', BUILD_COMMAND)
        stack = AsyncExitStack()
        # Registered before the graph is opened, so the synthesizer's worker
        # is ended whether the graph opened or not; the stack unwinds it
        # after the graph's own close.
        stack.push_async_callback(synthesizer.close)
        try:
            running.graph = await stack.enter_async_context(open_graph(settings))
        except GraphError as error:
            LOGGER.warning("api.startup graph=%s", error.code)
        # Said at start-up, so the owner learns before a question does that
        # its tick would be refused; the server starts all the same.
        health = cloud.state()
        if health.state == "NOT_READY":
            warn_cloud_not_ready(health, "startup")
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
            ApiError: raised_by_us,
            HTTPException: raised_by_framework,
            RequestValidationError: invalid_request,
        },
    )
    app.add_middleware(ErrorBoundary)
    # Added after the boundary, so that it wraps it: a 500 made by the
    # boundary leaves with the security headers and gets its log line. It
    # reads the token off `running`, which the lifespan fills at start-up.
    # The bind decides what `Host` the door admits, from the settings alone.
    # The limit of the path: the audio route is cut at the speech settings'
    # own limit at the door, as the rest are at the body's. Both come from
    # the settings, and on every route the route's own count is the same
    # number the door declared.
    app.add_middleware(
        Hardening,
        allowed_hosts=settings.allowed_hosts,
        max_body_bytes=settings.max_body_bytes,
        holder=running,
        any_address=settings.any_address,
        path_limits={TRANSCRIPTIONS_PATH: settings.speech_max_bytes},
    )
    api = APIRouter(prefix="/api", dependencies=[Depends(no_store)])
    # Built here, so that `create_app` keeps its signature. It is on the app's
    # state for what reaches for it from outside, a test turning its clock.
    tickets = TicketStore()
    app.state.tickets = tickets

    @api.get("/health", response_model=HealthResponse)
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
            cloud=cloud_state(cloud.state()),
            speech=speech_state(transcriber.state()),
            tts=tts_state(synthesizer.state()),
        )

    # The route counts the bytes it reads, so a body that declares no size, or
    # too small a one, is cut off at the limit as well. Its 413 goes through
    # `raised_by_framework` and so is the envelope.
    @api.post("/answers", max_body_size=settings.max_body_bytes)
    async def answers(
        request: AnswerRequest, _media_type: None = Depends(json_only)
    ) -> Answered | Refused:
        """Carry a validated question to the engine, to the cloud when it is ticked, and map what it answers to the wire."""
        result, model = await ask(
            request.question,
            running,
            settings,
            engine,
            check_ollama,
            cloud,
            request.use_cloud,
        )
        return refused(result) if result.is_refused else answered(result, model)

    # The door has already found the caller holding the token, and nothing
    # of a body is read: a ticket is asked for, not described.
    @api.post("/tickets", response_model=TicketIssued)
    async def issue_a_ticket() -> TicketIssued:
        """Make a ticket for the caller the door let in; it is worth one trade, for a minute."""
        return TicketIssued(ticket=tickets.issue())

    # The one address the door leaves open, so that a page holding a ticket
    # and no token can trade it. It counts the bytes it reads, as /answers does.
    @api.post(
        "/token", response_model=TokenGranted, max_body_size=settings.max_body_bytes
    )
    async def trade_a_ticket(
        request: TokenRequest, _media_type: None = Depends(json_only)
    ) -> TokenGranted:
        """Trade a ticket for the caller token, once; a ticket that is unknown, used or expired is 401."""
        if not tickets.redeem(request.ticket):
            raise ApiError(
                401,
                "INVALID_TICKET",
                INVALID_TICKET_MESSAGE,
                {"WWW-Authenticate": CHALLENGE},
            )
        token = running.token
        if token is None:
            # Not to be had: a ticket exists only behind a door that read the
            # token, and start-up fills it once. It would be a server serving
            # without a start-up, and it should be heard of.
            raise RuntimeError("the caller token was not read at start-up")
        return TokenGranted(token=token)

    # The one route that takes audio, as WAV and nothing else, at the limit
    # of the speech settings. It reads the body itself, so the count of the
    # route holds for a body no model of the framework parses. Its failures
    # are mapped, and neither the container nor a word of the transcript is
    # ever logged.
    @api.post("/transcriptions", max_body_size=settings.speech_max_bytes)
    async def transcriptions(
        request: Request, _media_type: None = Depends(wav_only)
    ) -> Transcribed:
        """Read the WAV the page heard, transcribe it on this machine, and hand the text back as a draft."""
        body = await request.body()
        try:
            text = await transcriber.transcribe(body)
        except BadWav:
            raise ApiError(422, "VALIDATION_ERROR", VALIDATION_ERROR_MESSAGE) from None
        except SpeechError as error:
            raise speech_error(error) from None
        return Transcribed(text=text)

    # The route that reads an answer aloud. The text is bounded by the
    # handler, the one place that knows the setting, and cannot be encoded
    # is refused there too: the worker speaks one protocol line, and a lone
    # surrogate has no bytes to speak. Its failures are mapped, and nothing
    # of the text or the audio is ever logged.
    @api.post("/speech", max_body_size=settings.max_body_bytes)
    async def speech(
        request: SpeechRequest, _media_type: None = Depends(json_only)
    ) -> Response:
        """Synthesize the answer's text on this machine and hand the WAV back."""
        text = request.text
        if len(text) > settings.tts_max_chars:
            raise ApiError(422, "VALIDATION_ERROR", VALIDATION_ERROR_MESSAGE)
        try:
            text.encode("utf-8")
        except UnicodeEncodeError:
            raise ApiError(422, "VALIDATION_ERROR", VALIDATION_ERROR_MESSAGE) from None
        try:
            audio = await synthesizer.synthesize(text)
        except TtsError as error:
            raise tts_error(error) from None
        # The audio is not a model for the framework to serialize, so the
        # answer is built here, not stored like every route's answer.
        return Response(
            content=audio,
            media_type="audio/wav",
            headers={"Cache-Control": "no-store"},
        )

    app.include_router(api)
    page_served = mount_built_page(app, settings.web_dist)
    return app


app = create_app()
