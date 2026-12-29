"""Tests for memory_of_you.mcp.engine_client: one request, with the token in its header and nowhere else, and every way the server can fail to answer."""

import asyncio
import json
import traceback
from pathlib import Path

import httpx
import pytest

from memory_of_you.api.token import read_token
from memory_of_you.errors import MoyError
from memory_of_you.mcp import wire
from memory_of_you.mcp.engine_client import (
    CONNECT_TIMEOUT_SECONDS,
    MAX_RESULT_CHARS,
    Answered,
    ApiFailure,
    EngineClient,
    EngineUnavailable,
    Refused,
    open_client,
)
from memory_of_you.mcp.settings import McpSettings

SERVER = "http://127.0.0.1:8000"
TOKEN = "made-up-token-for-tests-0123456789"
QUESTION = "Where did I work in 2024?"

# The table of the Contract, as the model reads each failure.
OUT_OF_RANGE_TEXT = "The question must be 1 to 500 characters long, once trimmed."
TOKEN_TEXT = (
    "moy-mcp has no caller token: the server has not been started for this "
    "data directory. Start it with just serve, then ask again."
)
UNREACHABLE_TEXT = (
    f"memory-of-you's server is not running at {SERVER}. "
    "Start it with just serve, then ask again."
)
UNAUTHORIZED_TEXT = (
    "The server refused moy-mcp's caller token. "
    "Restart just serve so that it reads the token file again."
)
WRONG_ADDRESS_TEXT = (
    f"The server at {SERVER} does not answer at that address. "
    "Set MOY_MCP_SERVER_URL to the address just serve uses."
)
TIMED_OUT_TEXT = (
    "The server took too long to answer: another question may be ahead of "
    "this one. Ask again in a moment."
)
UNREADABLE_TEXT = "The server's answer could not be read. Its log says why."
OVERSIZED_TEXT = (
    "The server's answer is longer than moy-mcp passes on. Ask a narrower question."
)


class Standing:
    """What stands in for `just serve`: it notes every request, and answers with one response or raises one error."""

    def __init__(
        self, answer: httpx.Response | None = None, error: Exception | None = None
    ) -> None:
        self.answer = answer
        self.error = error
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        return self.answer


def settings(data_dir: Path, timeout: float = 150.0) -> McpSettings:
    return McpSettings(
        data_dir=data_dir,
        MOY_MCP_SERVER_URL=SERVER,
        MOY_MCP_REQUEST_TIMEOUT_SECONDS=timeout,
    )


def token_file(data_dir: Path, token: str = TOKEN) -> Path:
    data_dir.mkdir(parents=True, exist_ok=True)
    path = data_dir / "api-token"
    path.write_text(token)
    return path


def ask(standing: Standing, question: str = QUESTION, *, data_dir: Path, timeout=150.0):
    """One question put through a client that talks to `standing`: what it returns, or raises."""

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(standing)) as http:
            client = EngineClient(http, settings(data_dir, timeout), read_token)
            return await client.ask(question)

    return asyncio.run(scenario())


def text_of(error: MoyError) -> str:
    """What the model reads: the message and the hint, as one text."""
    return " ".join(part for part in (error.message, error.hint) if part)


LOCAL = wire.ModelInfo(
    kind="local", name="deepseek-r1:7b"
)  # the model of every answer here


def answered(text: str = "You moved in March 2025.") -> httpx.Response:
    body = wire.Answered(model=LOCAL, answer=wire.AnswerBody(text=text, citations=[]))
    return httpx.Response(200, json=body.model_dump())


def refused(text: str = "Your history does not contain an answer to this."):
    body = wire.Refused(refusal=wire.RefusalBody(reason="NOT_IN_HISTORY", text=text))
    return httpx.Response(200, json=body.model_dump())


def envelope(status: int, code: str, message: str) -> httpx.Response:
    body = wire.ErrorEnvelope(error=wire.ErrorBody(code=code, message=message))
    return httpx.Response(status, json=body.model_dump())


# ---- Before any request ----


@pytest.mark.parametrize(
    "question", ["", " ", "  \n\t", "x" * 501, " " + "x" * 501 + " ", "\n\n"]
)
def test_a_question_out_of_range_is_refused_before_any_request(tmp_path, question):
    token_file(tmp_path)
    standing = Standing(answered())

    with pytest.raises(EngineUnavailable) as refused_:
        ask(standing, question, data_dir=tmp_path)

    assert refused_.value.code == "QUESTION_OUT_OF_RANGE"
    assert text_of(refused_.value) == OUT_OF_RANGE_TEXT
    assert standing.requests == []


@pytest.mark.parametrize("question", ["x", "x" * 500, "  x  "])
def test_a_question_in_range_is_sent_as_it_came(tmp_path, question):
    token_file(tmp_path)
    standing = Standing(answered())

    outcome = ask(standing, question, data_dir=tmp_path)

    assert outcome == Answered("You moved in March 2025.", ())
    [request] = standing.requests
    assert request.method == "POST"
    assert str(request.url) == f"{SERVER}/api/answers"
    assert json.loads(request.content) == {"question": question}


@pytest.mark.parametrize(
    "data_dir_there",
    ["absent", "no token file", "token with a space"],
)
def test_without_a_readable_token_no_request_is_made_and_nothing_is_made(
    tmp_path, data_dir_there
):
    data_dir = tmp_path / "data"
    if data_dir_there == "no token file":
        data_dir.mkdir()
    elif data_dir_there == "token with a space":
        token_file(data_dir, "has a space in it")
    standing = Standing(answered())
    before = (
        sorted(path.name for path in data_dir.iterdir()) if data_dir.exists() else None
    )

    with pytest.raises(EngineUnavailable) as refused_:
        ask(standing, data_dir=data_dir)

    assert refused_.value.code == "TOKEN_UNREADABLE"
    assert text_of(refused_.value) == TOKEN_TEXT
    assert standing.requests == []
    # Nothing made and nothing removed: the listing is as it was, absent directory included.
    after = (
        sorted(path.name for path in data_dir.iterdir()) if data_dir.exists() else None
    )
    assert after == before
    if data_dir_there != "token with a space":
        assert not (data_dir / "api-token").exists()


# ---- The transport ----


@pytest.mark.parametrize(
    "raised",
    [
        httpx.ConnectError("[Errno 111] Connection refused"),
        httpx.ConnectTimeout("Timed out while connecting"),
        httpx.ReadError("Connection reset by peer"),
        httpx.WriteTimeout("Timed out while writing"),
        httpx.PoolTimeout("Timed out waiting for a connection"),
    ],
)
def test_a_server_that_cannot_be_reached_is_named_with_the_way_to_start_it(
    tmp_path, raised
):
    token_file(tmp_path)

    with pytest.raises(EngineUnavailable) as refused_:
        ask(Standing(error=raised), data_dir=tmp_path)

    assert refused_.value.code == "SERVER_UNREACHABLE"
    assert text_of(refused_.value) == UNREACHABLE_TEXT


def test_a_read_timeout_is_timed_out(tmp_path):
    token_file(tmp_path)

    with pytest.raises(EngineUnavailable) as refused_:
        ask(
            Standing(error=httpx.ReadTimeout("Timed out while reading")),
            data_dir=tmp_path,
        )

    assert refused_.value.code == "TIMED_OUT"
    assert text_of(refused_.value) == TIMED_OUT_TEXT


def test_the_client_ignores_the_environment_follows_no_redirect_and_waits_as_configured(
    tmp_path, monkeypatch
):
    for name in (
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
    ):
        monkeypatch.setenv(name, "http://192.0.2.9:3128")

    client = open_client(settings(tmp_path, timeout=150.0))
    try:
        assert client.trust_env is False
        assert client.follow_redirects is False
        assert client.timeout.read == 150.0
        assert CONNECT_TIMEOUT_SECONDS == 5.0
        assert client.timeout.connect == CONNECT_TIMEOUT_SECONDS
    finally:
        asyncio.run(client.aclose())


def test_a_redirect_is_not_followed_and_is_not_an_answer(tmp_path):
    token_file(tmp_path)
    elsewhere = "http://192.0.2.9/elsewhere"
    standing = Standing(httpx.Response(302, headers={"Location": elsewhere}))

    with pytest.raises(EngineUnavailable) as refused_:
        ask(standing, data_dir=tmp_path)

    assert refused_.value.code == "UNREADABLE_ANSWER"
    assert text_of(refused_.value) == UNREADABLE_TEXT
    assert [str(request.url) for request in standing.requests] == [
        f"{SERVER}/api/answers"
    ]


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(
            httpx.Response(
                303,
                headers={"Location": "http://192.0.2.9/x"},
                json={"error": {"code": "NOT_FOUND", "message": "Not here."}},
            ),
            id="a-redirect-with-an-envelope",
        ),
        pytest.param(
            httpx.Response(
                201,
                json=wire.Answered(
                    model=LOCAL, answer=wire.AnswerBody(text="Made.", citations=[])
                ).model_dump(),
            ),
            id="a-201-with-an-answer",
        ),
        pytest.param(httpx.Response(204), id="a-204"),
        pytest.param(
            httpx.Response(401, content=b"Signed in elsewhere."),
            id="a-401-without-the-envelope",
        ),
        pytest.param(httpx.Response(404), id="a-404-without-the-envelope"),
    ],
)
def test_a_status_without_its_own_shape_is_unreadable(tmp_path, answer):
    """A 3xx is never read, a 2xx other than 200 is never an answer, and a failure needs the envelope."""
    token_file(tmp_path)

    with pytest.raises(EngineUnavailable) as refused_:
        ask(Standing(answer), data_dir=tmp_path)

    assert refused_.value.code == "UNREADABLE_ANSWER"
    assert text_of(refused_.value) == UNREADABLE_TEXT


# ---- What the server answers ----

ANSWER_TEXT = "You moved in March 2025."
REFUSAL_TEXT = "Your history does not contain an answer to this."


def test_an_answer_comes_back_with_its_citations(tmp_path):
    token_file(tmp_path)
    citation = wire.Citation(
        chat_id=1,
        chat_name="Work",
        message_id=10,
        sent_at=None,
        sender="Alice",
        excerpt="First day",
        source="telegram",
        source_label="Telegram",
    )
    standing = Standing(
        httpx.Response(
            200,
            json=wire.Answered(
                model=LOCAL,
                answer=wire.AnswerBody(text=ANSWER_TEXT, citations=[citation]),
            ).model_dump(),
        )
    )

    outcome = ask(standing, data_dir=tmp_path)

    assert outcome == Answered(ANSWER_TEXT, (citation,))


def test_a_refusal_comes_back_as_its_reason_and_sentence(tmp_path):
    token_file(tmp_path)
    standing = Standing(refused())

    outcome = ask(standing, data_dir=tmp_path)

    assert outcome == Refused("NOT_IN_HISTORY", REFUSAL_TEXT)


@pytest.mark.parametrize(
    ("answer", "code", "text"),
    [
        pytest.param(
            envelope(401, "UNAUTHORIZED", "The request carries no valid caller token."),
            "UNAUTHORIZED",
            UNAUTHORIZED_TEXT,
            id="401",
        ),
        pytest.param(
            envelope(
                400, "INVALID_HOST", "This server answers only on its own address."
            ),
            "WRONG_ADDRESS",
            WRONG_ADDRESS_TEXT,
            id="400-invalid-host",
        ),
    ],
)
def test_two_statuses_are_failures_of_this_module_under_their_own_texts(
    tmp_path, answer, code, text
):
    token_file(tmp_path)

    with pytest.raises(EngineUnavailable) as refused_:
        ask(Standing(answer), data_dir=tmp_path)

    assert refused_.value.code == code
    assert text_of(refused_.value) == text


@pytest.mark.parametrize(
    ("status", "code", "message"),
    [
        (503, "OLLAMA_UNREACHABLE", "Ollama cannot answer now. Missing models: a."),
        (
            503,
            "GRAPH_UNAVAILABLE",
            "The graph could not answer. The server log says why.",
        ),
        (504, "ANSWER_TIMEOUT", "The question took too long to answer."),
        (500, "INTERNAL_ERROR", "The server failed while handling the request."),
        (404, "NOT_FOUND", "There is nothing at this address."),
        (418, "TEAPOT", "Any code at all, and any message."),
        (400, "SOMETHING_ELSE", "A 400 that is not the host's."),
        (
            200,
            "NOT_FOUND",
            "An envelope where an answer was due: still the server's own failure.",
        ),
    ],
)
def test_every_other_status_with_the_envelope_comes_back_as_the_servers_own_failure(
    tmp_path, status, code, message
):
    token_file(tmp_path)

    outcome = ask(Standing(envelope(status, code, message)), data_dir=tmp_path)

    assert outcome == ApiFailure(code, message)


SENTINEL = "SENTINEL-body-text-7b3e"

UNREADABLE_BODIES = [
    pytest.param(503, b"not json at all", id="not-json"),
    pytest.param(503, b"", id="empty"),
    pytest.param(503, b"[]", id="a-list"),
    pytest.param(200, b'"a string"', id="a-string"),
    pytest.param(200, b"\xff\xfe not utf-8", id="not-utf-8"),
    pytest.param(
        200,
        f'{{"status": "PENDING", "note": "{SENTINEL}"}}'.encode(),
        id="a-fourth-shape",
    ),
    pytest.param(
        200,
        f'{{"answer": {{"text": "{SENTINEL}", "citations": []}}}}'.encode(),
        id="an-answer-without-a-status",
    ),
    pytest.param(
        200,
        b'{"status": "REFUSED"}',
        id="a-refusal-without-its-body",
    ),
    pytest.param(
        503,
        f'{{"status": "ANSWERED", "answer": {{"text": "{SENTINEL}", "citations": []}}}}'.encode(),
        id="an-answer-at-503",
    ),
    pytest.param(
        503,
        f'{{"error": {{"code": "lower_case", "message": "{SENTINEL}"}}}}'.encode(),
        id="a-lowercase-code",
    ),
    pytest.param(
        503,
        f'{{"error": {{"code": "A" * 33, "message": "{SENTINEL}"}}}}'.encode(),
        id="a-code-of-33-characters",
    ),
    pytest.param(
        503,
        f'{{"error": {{"code": "TOO_LONG", "message": "{SENTINEL}{"x" * 201}"}}}}'.encode(),
        id="a-message-of-more-than-200",
    ),
    pytest.param(
        503,
        f'{{"error": {{"code": "", "message": "{SENTINEL}"}}}}'.encode(),
        id="an-empty-code",
    ),
    pytest.param(503, f'{{"error": "{SENTINEL}"}}'.encode(), id="a-flat-envelope"),
]


@pytest.mark.parametrize(("status", "body"), UNREADABLE_BODIES)
def test_an_answer_that_cannot_be_read_says_so_and_nothing_of_itself(
    tmp_path, status, body
):
    token_file(tmp_path)

    with pytest.raises(EngineUnavailable) as refused_:
        ask(Standing(httpx.Response(status, content=body)), data_dir=tmp_path)

    assert refused_.value.code == "UNREADABLE_ANSWER"
    assert text_of(refused_.value) == UNREADABLE_TEXT
    assert SENTINEL not in "".join(traceback.format_exception(refused_.value))


@pytest.mark.parametrize("length", [MAX_RESULT_CHARS - 1, MAX_RESULT_CHARS])
def test_a_result_up_to_the_bound_passes(tmp_path, length):
    token_file(tmp_path)
    text = "x" * length

    outcome = ask(Standing(answered(text)), data_dir=tmp_path)

    assert outcome == Answered(text, ())


@pytest.mark.parametrize(
    "answer",
    [answered("x" * (MAX_RESULT_CHARS + 1)), refused("x" * (MAX_RESULT_CHARS + 1))],
)
def test_a_result_over_the_bound_is_refused(tmp_path, answer):
    token_file(tmp_path)

    with pytest.raises(EngineUnavailable) as refused_:
        ask(Standing(answer), data_dir=tmp_path)

    assert refused_.value.code == "OVERSIZED_ANSWER"
    assert text_of(refused_.value) == OVERSIZED_TEXT


# ---- The token ----


def test_the_token_is_in_the_header_of_the_one_request_and_nowhere_else(tmp_path):
    token_file(tmp_path)
    standing = Standing(answered())

    outcome = ask(standing, data_dir=tmp_path)

    [request] = standing.requests
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"
    assert [value for value in request.headers.values() if TOKEN in value] == [
        f"Bearer {TOKEN}"
    ]
    assert TOKEN not in str(request.url)
    assert TOKEN not in request.content.decode()
    assert TOKEN not in repr(outcome)
    assert TOKEN not in text_of(EngineUnavailable("X", "x"))


@pytest.mark.parametrize(
    "answer",
    [
        envelope(401, "UNAUTHORIZED", "The request carries no valid caller token."),
        envelope(400, "INVALID_HOST", "This server answers only on its own address."),
        httpx.Response(302, headers={"Location": "http://192.0.2.9/elsewhere"}),
        httpx.Response(503, content=b"\xff not utf-8"),
    ],
)
def test_no_text_of_this_module_holds_the_token(tmp_path, answer):
    """Every text here is a literal of the Contract, with the server's address as its only variable."""
    token_file(tmp_path)

    with pytest.raises(EngineUnavailable) as refused_:
        ask(Standing(answer), data_dir=tmp_path)

    assert TOKEN not in "".join(traceback.format_exception(refused_.value))


def test_the_servers_own_failure_is_returned_with_its_code_and_message_only(tmp_path):
    token_file(tmp_path)

    outcome = ask(
        Standing(envelope(503, "GRAPH_UNAVAILABLE", "The graph could not answer.")),
        data_dir=tmp_path,
    )

    assert outcome == ApiFailure("GRAPH_UNAVAILABLE", "The graph could not answer.")


def test_a_token_error_is_caught_and_never_chased_into_a_traceback(tmp_path):
    token_file(tmp_path, "has a space in it")
    standing = Standing(answered())

    with pytest.raises(EngineUnavailable) as refused_:
        ask(standing, data_dir=tmp_path)

    assert refused_.value.code == "TOKEN_UNREADABLE"
    assert refused_.value.__cause__ is None
    assert refused_.value.__suppress_context__ is True
    printed = "".join(traceback.format_exception(refused_.value))
    assert "TokenError" not in printed
    assert "has a space in it" not in printed
