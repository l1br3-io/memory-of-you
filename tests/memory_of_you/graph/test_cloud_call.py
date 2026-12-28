"""The cloud's one call: one request inside the admission, the six codes it fails by, the key in one place, and the one line it logs."""

import asyncio
import ipaddress
import logging
import re
import socket
import traceback
from dataclasses import asdict

import httpx2
import openai
import pytest

from memory_of_you.graph import cloud
from memory_of_you.graph.cloud import (
    ALLOWED_HEADERS,
    CLOUD_TIMEOUT_SECONDS,
    CloudError,
    OneAttemptClient,
    build_http,
)
from memory_of_you.graph.cloud_key import read_key
from memory_of_you.guard import Admission, GuardError, current_admission
from memory_of_you.logging_setup import setup_logging
from memory_of_you.settings import AppSettings
from tests.memory_of_you.fakes.cloud import (
    BASE_URL,
    HOST,
    KEY,
    LOCAL_MODEL,
    PINNED,
    PROVIDER,
    QUESTION,
    READY,
    Answering,
    FakeResolve,
    Hanging,
    ask,
    completer,
    make_key,
)

LOGGER = "memory_of_you.graph.cloud"
ELSEWHERE = "https://elsewhere.example/v1/chat/completions"
# Each must appear only where its test says it may.
SENTINELS = (KEY, PROVIDER, QUESTION, LOCAL_MODEL)


@pytest.fixture
def logged_as_in_production(caplog):
    """Logging as the entry points set it up, and every level captured.

    `setup_logging` cuts Graphiti's logger off and holds the SDK's at WARNING;
    the root at DEBUG lets anything else through, so a line that should not
    exist is seen.
    """
    setup_logging(AppSettings())
    with caplog.at_level(logging.DEBUG):
        yield caplog


def shaped(line: str) -> str:
    """The line with its seconds replaced, so a timing never fails a test."""
    return re.sub(r"seconds=\d+\.\d", "seconds=N", line)


def cloud_lines(caplog) -> list[str]:
    """What the completer's logger said."""
    return [
        shaped(record.getMessage())
        for record in caplog.records
        if record.name == LOGGER
    ]


def everything_printed(error: BaseException) -> str:
    """What a traceback of `error` prints, its cause's and its context's included."""
    return "".join(traceback.format_exception(error))


class ReadingKey:
    """The real key reader, counted."""

    def __init__(self) -> None:
        self.reads = 0

    def __call__(self, data_dir):
        self.reads += 1
        return read_key(data_dir)


def sdk_clients_built(monkeypatch) -> list:
    """Record each SDK client the module builds, with the arguments it was given."""
    built = []
    real = cloud.AsyncOpenAI

    def recording(*args, **kwargs):
        client = real(*args, **kwargs)
        built.append((client, kwargs))
        return client

    monkeypatch.setattr(cloud, "AsyncOpenAI", recording)
    return built


# ---- One request, inside the admission ----


def test_one_call_is_one_request_inside_an_admission_pinned_to_what_came_back(
    tmp_path, logged_as_in_production, monkeypatch, caplog
):
    make_key(tmp_path)
    transport = Answering()
    built, transport, lookup = completer(tmp_path, answering=transport, **READY)
    built_clients = sdk_clients_built(monkeypatch)

    reply = asyncio.run(ask(built))

    assert reply.answer == "fine"
    assert lookup.calls == [(HOST, 443)]
    pinned = frozenset({ipaddress.ip_address(PINNED)})
    assert transport.admissions == [Admission(HOST, pinned)]
    assert current_admission() is None
    assert len(transport.requests) == 1
    # The SDK's client, as it was built for this one call alone, and closed.
    [(client, given)] = built_clients
    assert {name: value for name, value in given.items() if name != "http_client"} == {
        "api_key": KEY,
        "base_url": BASE_URL,
        "timeout": CLOUD_TIMEOUT_SECONDS,
        "max_retries": 0,
    }
    assert client.max_retries == 0
    http = given["http_client"]
    assert http.trust_env is False
    assert http.follow_redirects is False
    assert client.is_closed()
    assert cloud_lines(caplog) == ["cloud.call ok requests=1 seconds=N"]
    for sentinel in SENTINELS:
        assert sentinel not in caplog.text


def test_the_key_is_read_again_at_each_call(tmp_path):
    make_key(tmp_path)
    reader = ReadingKey()
    built, transport, _ = completer(tmp_path, read=reader, **READY)

    for _ in range(2):
        asyncio.run(ask(built))

    assert reader.reads == 2
    assert len(transport.requests) == 2


# ---- Premise 2: four failures, one request each ----


@pytest.mark.parametrize(
    ("answering", "code"),
    [
        pytest.param(Answering(status=429), "CLOUD_BUSY", id="answers 429"),
        pytest.param(Answering(status=500), "CLOUD_FAILED", id="answers 500"),
        pytest.param(
            Answering(content="not json"),
            "CLOUD_FAILED",
            id="answers a body that is not JSON",
        ),
        pytest.param(
            Answering(fail=httpx2.ConnectError("refused")),
            "CLOUD_UNREACHABLE",
            id="raises a connection error",
        ),
    ],
)
def test_premise_2_four_failures_are_one_request_each_and_the_code_of_the_table(
    tmp_path, answering, code
):
    make_key(tmp_path)
    built, transport, _ = completer(tmp_path, answering=answering, **READY)

    with pytest.raises(CloudError) as failed:
        asyncio.run(ask(built))

    assert failed.value.code == code
    # A second request means a retry path was missed.
    assert len(transport.requests) == 1


# ---- The six codes by what happened ----

CODES = [
    # what the transport does, what the lookup raises, the code, the status, the cause, requests sent
    pytest.param(
        Answering(status=401),
        None,
        "CLOUD_KEY_REFUSED",
        401,
        "AuthenticationError",
        1,
        id="401",
    ),
    pytest.param(
        Answering(status=403),
        None,
        "CLOUD_KEY_REFUSED",
        403,
        "PermissionDeniedError",
        1,
        id="403",
    ),
    pytest.param(
        Answering(status=400),
        None,
        "CLOUD_BAD_REQUEST",
        400,
        "BadRequestError",
        1,
        id="400",
    ),
    pytest.param(
        Answering(status=404),
        None,
        "CLOUD_BAD_REQUEST",
        404,
        "NotFoundError",
        1,
        id="404",
    ),
    pytest.param(
        Answering(status=422),
        None,
        "CLOUD_BAD_REQUEST",
        422,
        "UnprocessableEntityError",
        1,
        id="422",
    ),
    pytest.param(
        Answering(status=429), None, "CLOUD_BUSY", 429, "RateLimitError", 1, id="429"
    ),
    pytest.param(
        Answering(status=500),
        None,
        "CLOUD_FAILED",
        500,
        "InternalServerError",
        1,
        id="500",
    ),
    pytest.param(
        Answering(status=502),
        None,
        "CLOUD_FAILED",
        502,
        "InternalServerError",
        1,
        id="502",
    ),
    pytest.param(
        Answering(status=302, headers={"location": ELSEWHERE}),
        None,
        "CLOUD_FAILED",
        302,
        "APIStatusError",
        1,
        id="a redirect, not followed",
    ),
    pytest.param(
        Answering(content=""),
        None,
        "CLOUD_FAILED",
        None,
        "EmptyResponseError",
        1,
        id="an empty reply",
    ),
    pytest.param(
        Answering(content="not json"),
        None,
        "CLOUD_FAILED",
        None,
        "JSONDecodeError",
        1,
        id="a reply that is not JSON",
    ),
    pytest.param(
        Answering(content='{"other": 1}'),
        None,
        "CLOUD_FAILED",
        None,
        "ValidationError",
        1,
        id="a reply that does not fit the model",
    ),
    pytest.param(
        Answering(fail=httpx2.ConnectError("refused")),
        None,
        "CLOUD_UNREACHABLE",
        None,
        "ConnectError",
        1,
        id="a connection failure",
    ),
    pytest.param(
        Answering(fail=httpx2.ReadTimeout("late")),
        None,
        "CLOUD_UNREACHABLE",
        None,
        "ReadTimeout",
        1,
        id="a timeout",
    ),
    pytest.param(
        Answering(fail=RuntimeError("anything else")),
        None,
        "CLOUD_FAILED",
        None,
        "RuntimeError",
        1,
        id="anything else",
    ),
    pytest.param(
        None,
        socket.gaierror(socket.EAI_NONAME, "Name or service not known"),
        "CLOUD_UNREACHABLE",
        None,
        "gaierror",
        0,
        id="a name that does not resolve",
    ),
    pytest.param(
        None,
        GuardError("NON_LOOPBACK_REFUSED", "Refused a name lookup.", ""),
        "CLOUD_UNREACHABLE",
        None,
        "GuardError",
        0,
        id="the guard refuses",
    ),
]


@pytest.mark.parametrize(
    ("answering", "lookup_fails", "code", "status", "cause", "sent"), CODES
)
def test_the_code_by_what_happened(
    tmp_path,
    logged_as_in_production,
    answering,
    lookup_fails,
    code,
    status,
    cause,
    sent,
    caplog,
):
    make_key(tmp_path)
    transport = answering or Answering()
    built, transport, _ = completer(
        tmp_path,
        answering=transport,
        lookup=FakeResolve(fails_with=lookup_fails),
        **READY,
    )

    with pytest.raises(CloudError) as failed:
        asyncio.run(ask(built))

    error = failed.value
    assert (error.code, error.status, error.cause) == (code, status, cause)
    assert len(transport.requests) == sent
    assert current_admission() is None
    shown = status if status is not None else "none"
    assert cloud_lines(caplog) == [
        f"cloud.call failed requests={sent} code={code} status={shown} cause={cause} seconds=N"
    ]
    for sentinel in (KEY, PROVIDER, QUESTION):
        assert sentinel not in everything_printed(error) + str(error)
        assert sentinel not in caplog.text


def test_a_redirect_is_not_followed(tmp_path):
    make_key(tmp_path)
    built, transport, _ = completer(
        tmp_path,
        answering=Answering(status=302, headers={"location": ELSEWHERE}),
        **READY,
    )

    with pytest.raises(CloudError) as failed:
        asyncio.run(ask(built))

    assert failed.value.code == "CLOUD_FAILED"
    assert [str(request.url) for request in transport.requests] == [
        f"{BASE_URL}/chat/completions"
    ]


# ---- Not configured: nothing looked up, nothing sent ----


def test_a_setting_missing_is_not_configured_and_the_key_is_not_even_read(
    tmp_path, logged_as_in_production, caplog
):
    make_key(tmp_path)
    reader = ReadingKey()
    built, transport, lookup = completer(
        tmp_path, read=reader, cloud_llm_base_url=BASE_URL
    )

    with pytest.raises(CloudError) as failed:
        asyncio.run(ask(built))

    assert failed.value.code == "CLOUD_NOT_CONFIGURED"
    assert reader.reads == 0
    assert lookup.calls == []
    assert transport.requests == []
    assert cloud_lines(caplog) == [
        "cloud.call failed requests=0 code=CLOUD_NOT_CONFIGURED status=none cause=none seconds=N"
    ]


@pytest.mark.parametrize(
    ("key_content", "code"),
    [(None, "CLOUD_NOT_CONFIGURED"), (f"{KEY} with a space", "CLOUD_KEY_REFUSED")],
    ids=["the key file is absent", "the key file breaks a rule"],
)
def test_without_a_usable_key_nothing_is_looked_up_or_sent(tmp_path, key_content, code):
    if key_content is not None:
        make_key(tmp_path, key_content)
    built, transport, lookup = completer(tmp_path, **READY)

    with pytest.raises(CloudError) as failed:
        asyncio.run(ask(built))

    assert failed.value.code == code
    assert lookup.calls == []
    assert transport.requests == []


# ---- A second request ----


def test_a_second_request_in_one_call_is_refused_before_it_is_sent(
    tmp_path, monkeypatch
):
    make_key(tmp_path)
    built, transport, _ = completer(tmp_path, answering=Answering(status=500), **READY)
    real = cloud.OneAttemptClient

    class AskingTwice(real):
        """Stands in for a retry path nobody closed: a failure is asked again."""

        async def _generate_response_with_retry(self, messages, *args, **kwargs):
            try:
                return await super()._generate_response_with_retry(
                    messages, *args, **kwargs
                )
            except openai.InternalServerError:
                return await super()._generate_response_with_retry(
                    messages, *args, **kwargs
                )

    monkeypatch.setattr(cloud, "OneAttemptClient", AskingTwice)

    with pytest.raises(CloudError) as failed:
        asyncio.run(ask(built))

    assert failed.value.code == "CLOUD_FAILED"
    assert failed.value.cause == "SecondRequest"
    # The first went out and was answered 500; the second never reached the transport.
    assert len(transport.requests) == 1


def test_the_hook_of_one_call_filters_the_headers_and_refuses_the_second_request():
    gate = cloud._RequestGate(KEY)
    seen = []
    http = build_http(
        httpx2.MockTransport(
            lambda request: seen.append(request) or httpx2.Response(200)
        ),
        hook=gate,
    )
    # The request comes with another credential and a header the allowlist
    # does not name; neither is what leaves.
    request = httpx2.Request(
        "POST",
        BASE_URL,
        headers={
            "Authorization": "Bearer MARKER-another-credential-c4d9",
            "X-Stainless-Os": "Linux",
        },
    )

    async def twice():
        await http.send(request)
        with pytest.raises(cloud.SecondRequest):
            await http.send(httpx2.Request("POST", BASE_URL))
        await http.aclose()

    asyncio.run(twice())

    assert len(seen) == 1
    assert "x-stainless-os" not in seen[0].headers
    assert seen[0].headers["authorization"] == f"Bearer {KEY}"
    assert gate.requests == 1
    assert gate.refused is True


# ---- No retry but the engine's own ----


def test_graphitis_retry_wrapper_is_replaced_by_one_attempt():
    assert "_generate_response_with_retry" in OneAttemptClient.__dict__
    base = OneAttemptClient.__mro__[1]._generate_response_with_retry
    assert OneAttemptClient._generate_response_with_retry is not base


# ---- The key in one place; the provider's text nowhere ----


def test_the_key_is_in_the_authorization_header_and_nowhere_else(
    tmp_path, logged_as_in_production, caplog
):
    make_key(tmp_path)
    built, transport, _ = completer(tmp_path, answering=Answering(status=400), **READY)

    with pytest.raises(CloudError) as failed:
        asyncio.run(ask(built))

    request = transport.requests[0]
    assert request.headers["authorization"] == f"Bearer {KEY}"
    for name, value in request.headers.items():
        if name != "authorization":
            assert KEY not in value
    assert KEY not in str(request.url)
    assert KEY not in request.content.decode()
    printed = (
        everything_printed(failed.value)
        + str(failed.value)
        + repr(vars(failed.value))
        + repr(asdict(built.state()))
    )
    assert KEY not in printed
    assert KEY not in caplog.text


def test_the_providers_text_is_in_no_log_line_and_no_exception_chain(
    tmp_path, logged_as_in_production, caplog
):
    make_key(tmp_path)
    built, _, _ = completer(tmp_path, answering=Answering(status=400), **READY)

    with pytest.raises(CloudError) as failed:
        asyncio.run(ask(built))

    error = failed.value
    assert error.__cause__ is None
    assert error.__context__ is None
    assert PROVIDER not in everything_printed(error)
    assert PROVIDER not in str(error)
    # Graphiti logs the exception's text before it raises again: cut off, it
    # reaches no handler, at DEBUG as at any other level.
    assert PROVIDER not in caplog.text
    assert cloud_lines(caplog) == [
        "cloud.call failed requests=1 code=CLOUD_BAD_REQUEST status=400 cause=BadRequestError seconds=N"
    ]


# ---- One log line per cloud call ----


def test_one_log_line_per_cloud_call(tmp_path, logged_as_in_production, caplog):
    make_key(tmp_path)
    transport = Answering()
    built, transport, _ = completer(tmp_path, answering=transport, **READY)

    asyncio.run(ask(built))
    transport.status = 429
    with pytest.raises(CloudError):
        asyncio.run(ask(built))
    transport.status = 200
    asyncio.run(ask(built))

    assert cloud_lines(caplog) == [
        "cloud.call ok requests=1 seconds=N",
        "cloud.call failed requests=1 code=CLOUD_BUSY status=429 cause=RateLimitError seconds=N",
        "cloud.call ok requests=1 seconds=N",
    ]
    for sentinel in SENTINELS:
        assert sentinel not in caplog.text


# ---- Out of time ----


def test_the_clouds_bound_ends_a_provider_that_hangs_as_unreachable(
    tmp_path, monkeypatch, logged_as_in_production, caplog
):
    monkeypatch.setattr(cloud, "CLOUD_TIMEOUT_SECONDS", 0.05)
    make_key(tmp_path)
    hanging = Hanging()
    built, _, _ = completer(tmp_path, transport=hanging.transport, **READY)

    with pytest.raises(CloudError) as failed:
        asyncio.run(ask(built))

    assert failed.value.code == "CLOUD_UNREACHABLE"
    assert failed.value.cause == "ReadTimeout"
    assert failed.value.status is None
    assert len(hanging.requests) == 1
    assert current_admission() is None
    assert cloud_lines(caplog) == [
        "cloud.call failed requests=1 code=CLOUD_UNREACHABLE status=none cause=ReadTimeout seconds=N"
    ]


def test_an_admission_left_open_is_closed_when_the_call_is_cancelled(tmp_path):
    make_key(tmp_path)
    hanging = Hanging(forever=True)
    built, _, _ = completer(tmp_path, transport=hanging.transport, **READY)

    async def cancelled_while_the_provider_hangs() -> None:
        call = asyncio.create_task(ask(built))
        await asyncio.wait_for(hanging.arrived.wait(), timeout=5)
        assert current_admission() is not None
        call.cancel()
        with pytest.raises(asyncio.CancelledError):
            await call
        assert current_admission() is None

    asyncio.run(cancelled_while_the_provider_hangs())
    assert len(hanging.requests) == 1


# ---- The key is the credential ----


def test_the_hook_writes_the_key_into_the_authorization_header_whatever_came_before():
    # The SDK merges headers from OPENAI_CUSTOM_HEADERS after its own, so a
    # credential in the shell would reach the provider in place of the key.
    transport = Answering()
    gate = cloud._RequestGate(KEY)
    http = build_http(transport.transport, hook=gate)

    async def sent_with_another_credential() -> None:
        await http.post(
            ELSEWHERE,
            json={"a": 1},
            headers={
                "Authorization": "Bearer MARKER-another-credential-c4d9",
                "X-Shell-Sentinel": "MARKER-shell-header-e8f2",
            },
        )
        await http.aclose()

    asyncio.run(sent_with_another_credential())

    (request,) = transport.requests
    assert request.headers["authorization"] == f"Bearer {KEY}"
    assert "MARKER-another-credential" not in str(request.headers)
    assert set(request.headers) <= set(ALLOWED_HEADERS)
