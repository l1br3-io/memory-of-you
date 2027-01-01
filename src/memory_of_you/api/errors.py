"""The error envelope: one shape for every failure, a stable code, and a message that names nothing."""

import logging

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from memory_of_you.api.schemas import ErrorBody, ErrorEnvelope
from memory_of_you.graph import CloudError
from memory_of_you.ollama import OllamaStatus
from memory_of_you.speech.transcriber import SpeechError

LOGGER = logging.getLogger(__name__)

NOT_FOUND_MESSAGE = "There is nothing at this address."
METHOD_NOT_ALLOWED_MESSAGE = "This address does not answer that method."
VALIDATION_ERROR_MESSAGE = "The request is not valid."
UNSUPPORTED_MEDIA_TYPE_MESSAGE = "Send the request as JSON."
ANSWER_TIMEOUT_MESSAGE = "The question took too long to answer."
GRAPH_UNAVAILABLE_MESSAGE = "The graph could not answer. The server log says why."
PAYLOAD_TOO_LARGE_MESSAGE = "The request is too large."
INVALID_HOST_MESSAGE = "This server answers only on its own address."
UNAUTHORIZED_MESSAGE = "The request carries no valid caller token."
INVALID_TICKET_MESSAGE = "The ticket is not valid."
INTERNAL_ERROR_MESSAGE = "The server failed while handling the request."
WAV_ONLY_MESSAGE = "Send the request as WAV audio."
SPEECH_NOT_CONFIGURED_MESSAGE = (
    "Speech recognition is not set up. The server log says what is missing."
)
SPEECH_FAILED_MESSAGE = "Speech recognition failed. The server log says why."
TTS_NOT_CONFIGURED_MESSAGE = (
    "Reading aloud is not set up. The server log says what is missing."
)
TTS_FAILED_MESSAGE = "Reading aloud failed. The server log says why."


class ApiError(Exception):
    """A failure this module raises on purpose: a status, a code of the contract, a message that is safe to show, and the headers that status calls for."""

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.message = message
        self.headers = headers


def error_response(
    status: int, code: str, message: str, headers: dict[str, str] | None = None
) -> JSONResponse:
    """A failure as the envelope, the one error shape, never to be stored by the browser."""
    envelope = ErrorEnvelope(error=ErrorBody(code=code, message=message))
    never_stored = {"Cache-Control": "no-store", **(headers or {})}
    return JSONResponse(envelope.model_dump(), status_code=status, headers=never_stored)


async def raised_by_us(request: Request, error: ApiError) -> JSONResponse:
    """A failure this module raised on purpose, in the envelope with its own code, message and headers."""
    return error_response(error.status, error.code, error.message, error.headers)


def sorted_by_ollama(status: OllamaStatus) -> ApiError:
    """A graph failure, sorted by what Ollama serves now, so the owner learns whether to start Ollama or look at the graph."""
    missing = list(status.missing_models)
    if not status.is_reachable or missing:
        return ApiError(
            503,
            "OLLAMA_UNREACHABLE",
            f"Ollama cannot answer now. Missing models: {', '.join(missing)}.",
        )
    return ApiError(503, "GRAPH_UNAVAILABLE", GRAPH_UNAVAILABLE_MESSAGE)


def cloud_failure(error: CloudError) -> ApiError:
    """A cloud failure as its own 503: the code and the message of the cloud's table, and neither the cause nor anything the provider said."""
    return ApiError(503, error.code, error.message)


def speech_error(error: SpeechError) -> ApiError:
    """A transcription that cannot run or failed, as its own 503: the code of the failure and the fixed message that says the log has the why, and neither the cause nor anything of the audio or the text."""
    message = (
        SPEECH_NOT_CONFIGURED_MESSAGE
        if error.code == "SPEECH_NOT_CONFIGURED"
        else SPEECH_FAILED_MESSAGE
    )
    return ApiError(503, error.code, message)


async def raised_by_framework(request: Request, error: HTTPException) -> JSONResponse:
    """A failure the framework raised on its own, in the envelope: the router's 404 and 405, which keep the framework's `Allow` header, and the 413 of the route's body limit.

    Any other `HTTPException` is a status the contract does not list, so it is
    left to rise: the boundary reports it as the internal error it is.
    """
    if error.status_code == 404:
        return error_response(404, "NOT_FOUND", NOT_FOUND_MESSAGE, error.headers)
    if error.status_code == 405:
        return error_response(
            405, "METHOD_NOT_ALLOWED", METHOD_NOT_ALLOWED_MESSAGE, error.headers
        )
    if error.status_code == 413:
        return error_response(413, "PAYLOAD_TOO_LARGE", PAYLOAD_TOO_LARGE_MESSAGE)
    raise error


async def invalid_request(
    request: Request, error: RequestValidationError
) -> JSONResponse:
    """A request FastAPI could not validate. What it found wrong holds the request's own content, so nothing of it is repeated."""
    return error_response(422, "VALIDATION_ERROR", VALIDATION_ERROR_MESSAGE)


class ErrorBoundary:
    """The middleware that turns an exception nobody mapped into the 500 envelope.

    It has to catch the exception itself: the framework's own error layer sends
    a plain 500 and then raises the exception again for the server to print,
    which would put its text and its traceback in the log.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def track(message: Message) -> None:
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, receive, track)
        except Exception as error:
            LOGGER.error("api.request_failed exception=%s", type(error).__name__)
            if started:
                raise  # the response is on its way and cannot be replaced
            response = error_response(500, "INTERNAL_ERROR", INTERNAL_ERROR_MESSAGE)
            await response(scope, receive, send)
