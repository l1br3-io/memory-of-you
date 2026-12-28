"""The engine client: the one place that opens the network. It puts one question to the running server over loopback, with the caller token in the header of the one request, and comes back with an answer, a refusal or the server's own failure."""

from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

import httpx

from memory_of_you.api.token import TokenError
from memory_of_you.errors import MoyError
from memory_of_you.mcp import wire
from memory_of_you.mcp.settings import McpSettings

CONNECT_TIMEOUT_SECONDS = 5.0  # to open a connection; the question has the other
MAX_RESULT_CHARS = 8000  # of the text of an answer, and of a refusal's sentence
ANSWERS_PATH = "/api/answers"

# What the model reads under each code, from the table of the Contract.
QUESTION_TEXT = (
    f"The question must be 1 to {wire.QUESTION_MAX_CHARS} characters long, "
    "once trimmed."
)
TOKEN_MESSAGE = (
    "moy-mcp has no caller token: the server has not been started for this "
    "data directory."
)
START_THE_SERVER = "Start it with just serve, then ask again."
UNREACHABLE_MESSAGE = "memory-of-you's server is not running at {server_url}."
UNAUTHORIZED_TEXT = (
    "The server refused moy-mcp's caller token. "
    "Restart just serve so that it reads the token file again."
)
WRONG_ADDRESS_MESSAGE = "The server at {server_url} does not answer at that address."
WRONG_ADDRESS_HINT = "Set MOY_MCP_SERVER_URL to the address just serve uses."
TIMED_OUT_TEXT = (
    "The server took too long to answer: another question may be ahead of "
    "this one. Ask again in a moment."
)
UNREADABLE_TEXT = "The server's answer could not be read. Its log says why."
OVERSIZED_MESSAGE = "The server's answer is longer than moy-mcp passes on."
OVERSIZED_HINT = "Ask a narrower question."


class Answered(NamedTuple):
    """A question answered: the text and the messages it rests on."""

    text: str
    citations: tuple[wire.Citation, ...]


class Refused(NamedTuple):
    """A question the engine refused: its reason and its sentence."""

    reason: wire.RefusalReason
    text: str


class ApiFailure(NamedTuple):
    """The server's own failure: its code and its message, each within its bound."""

    code: str
    message: str


type Outcome = Answered | Refused | ApiFailure
type TokenReader = Callable[[Path], str]


class EngineUnavailable(MoyError):
    """The server could not be asked, or its answer could not be read."""


def open_client(settings: McpSettings) -> httpx.AsyncClient:
    """A client that asks nothing but the server's address: no proxy of the environment, no redirect followed, and the two timeouts of the Contract."""
    return httpx.AsyncClient(
        trust_env=False,
        follow_redirects=False,
        timeout=httpx.Timeout(
            settings.request_timeout_seconds, connect=CONNECT_TIMEOUT_SECONDS
        ),
    )


class EngineClient:
    """The ask engine as this module reaches it: through the running server, never the graph."""

    def __init__(
        self, http: httpx.AsyncClient, settings: McpSettings, read_token: TokenReader
    ) -> None:
        self._http = http
        self._settings = settings
        self._read_token = read_token
        self._url = settings.server_url.rstrip("/") + ANSWERS_PATH

    async def ask(self, question: str) -> Outcome:
        """Put one question to the server, once; what comes back, or `EngineUnavailable` under a code of the Contract."""
        if not wire.question_in_range(question):
            raise EngineUnavailable("QUESTION_OUT_OF_RANGE", QUESTION_TEXT)
        try:
            token = self._read_token(self._settings.data_dir)
        except TokenError:
            # Not chained: a `TokenError` names the token file's path.
            raise EngineUnavailable(
                "TOKEN_UNREADABLE", TOKEN_MESSAGE, START_THE_SERVER
            ) from None
        try:
            response = await self._http.post(
                self._url,
                json={"question": question},
                headers={"Authorization": f"Bearer {token}"},
            )
        except httpx.ReadTimeout:
            raise EngineUnavailable("TIMED_OUT", TIMED_OUT_TEXT) from None
        except httpx.HTTPError:
            raise EngineUnavailable(
                "SERVER_UNREACHABLE",
                UNREACHABLE_MESSAGE.format(server_url=self._settings.server_url),
                START_THE_SERVER,
            ) from None
        return self._outcome_of(response)

    def _outcome_of(self, response: httpx.Response) -> Outcome:
        """The outcome of a response: its status and its one shape decide, and nothing of a body that cannot be read is passed on."""
        status = response.status_code
        if 300 <= status < 400:
            # Followed by no client of this module, whatever the body says: the server sends none on this route.
            raise EngineUnavailable("UNREADABLE_ANSWER", UNREADABLE_TEXT)
        try:
            held = wire.parse_body(response.json())
        except (ValueError, RecursionError):
            # Not JSON, not UTF-8, or not one of the three shapes within their bounds.
            raise EngineUnavailable("UNREADABLE_ANSWER", UNREADABLE_TEXT) from None
        if isinstance(held, wire.ErrorEnvelope):
            return self._failure_of(status, held.error)
        if status != 200:
            raise EngineUnavailable("UNREADABLE_ANSWER", UNREADABLE_TEXT)
        if isinstance(held, wire.Refused):
            self._within_bound(held.refusal.text)
            return Refused(held.refusal.reason, held.refusal.text)
        self._within_bound(held.answer.text)
        return Answered(held.answer.text, tuple(held.answer.citations))

    def _failure_of(self, status: int, error: wire.ErrorBody) -> Outcome:
        """A status with the envelope: two are this module's own failures, the rest are the server's."""
        if status == 401:
            raise EngineUnavailable("UNAUTHORIZED", UNAUTHORIZED_TEXT)
        if status == 400 and error.code == "INVALID_HOST":
            raise EngineUnavailable(
                "WRONG_ADDRESS",
                WRONG_ADDRESS_MESSAGE.format(server_url=self._settings.server_url),
                WRONG_ADDRESS_HINT,
            )
        return ApiFailure(error.code, error.message)

    @staticmethod
    def _within_bound(text: str) -> None:
        if len(text) > MAX_RESULT_CHARS:
            raise EngineUnavailable(
                "OVERSIZED_ANSWER", OVERSIZED_MESSAGE, OVERSIZED_HINT
            )
