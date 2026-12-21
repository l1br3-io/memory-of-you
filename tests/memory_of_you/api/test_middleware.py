"""Tests for memory_of_you.api.middleware: a foreign Host is refused before routing, and every response carries the security headers."""

import json

import pytest

from memory_of_you.api.middleware import body_size_declared
from memory_of_you.ask import Answer, AskTimeout, RefusalReason
from tests.memory_of_you.api.conftest import (
    BODY_LIMIT,
    JSON,
    QUESTION,
    TOO_LARGE,
    ScriptedEngine,
    envelope,
)
from tests.memory_of_you.api.test_answers import A_GRAPH_ERROR, AN_ANSWER

REFUSED_HOST = {
    "error": {
        "code": "INVALID_HOST",
        "message": "This server answers only on its own address.",
    }
}

SECURITY_HEADERS = {
    "content-security-policy": "default-src 'self'; script-src 'self'; "
    "style-src 'self'; img-src 'self' data:; connect-src 'self'; "
    "base-uri 'self'; form-action 'self'; frame-ancestors 'none'",
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "strict-origin-when-cross-origin",
    "permissions-policy": "camera=(), microphone=(), geolocation=()",
}


def carrying(response, expected: int) -> None:
    """Check that `response` has the status and carries the five headers, and neither HSTS nor CORS."""
    assert response.status_code == expected
    for name, value in SECURITY_HEADERS.items():
        assert response.headers[name] == value
    assert "strict-transport-security" not in response.headers
    assert not any(name.startswith("access-control-") for name in response.headers)


# ---- The first test of the area ----


def test_a_foreign_host_is_refused_before_routing_and_the_engine_is_never_called(
    api,
):
    api.engine = ScriptedEngine(AN_ANSWER)

    with api.serving() as client:
        response = client.post(
            "/api/answers", json=QUESTION, headers={"host": "evil.example"}
        )

    assert response.status_code == 400
    assert response.json() == REFUSED_HOST
    assert api.engine.calls == []


@pytest.mark.parametrize(
    "method, path",
    [("get", "/api/health"), ("get", "/api/nope"), ("post", "/api/answers")],
    ids=["health", "an unknown path", "the ask path"],
)
def test_a_foreign_host_is_refused_whatever_the_path_even_an_unknown_one(
    api, method, path
):
    with api.serving() as client:
        response = getattr(client, method)(path, headers={"host": "evil.example"})

    assert (
        response.status_code == 400
    )  # routing never ran: an unknown path is not a 404
    assert response.json() == REFUSED_HOST


@pytest.mark.parametrize(
    "host",
    [
        "evil.example:8000",
        "127.0.0.1.evil.example",
        "localhost.evil.example",
        "127.0.0.1@evil.example",
        "evil.example@127.0.0.1",
        "127.0.0.2",
        "0.0.0.0",
        "[::1",
        "[::2]:8000",
        "",
    ],
    ids=[
        "a port on a foreign name",
        "the local address as a prefix",
        "localhost as a prefix",
        "userinfo before",
        "userinfo after",
        "another loopback address",
        "every address",
        "a bracket never closed",
        "another IPv6 address",
        "no host at all",
    ],
)
def test_nothing_that_is_not_one_of_the_allowed_hosts_passes(api, host):
    with api.serving() as client:
        response = client.get("/api/health", headers={"host": host})

    assert response.status_code == 400
    assert envelope(response)["code"] == "INVALID_HOST"


@pytest.mark.parametrize(
    "host",
    [
        "127.0.0.1",
        "127.0.0.1:8000",
        "localhost",
        "localhost:8000",
        "[::1]",
        "[::1]:8000",
        "LOCALHOST:8000",
    ],
    ids=[
        "an address",
        "an address and a port",
        "a name",
        "a name and a port",
        "brackets",
        "brackets and a port",
        "upper case",
    ],
)
def test_the_allowed_hosts_pass_with_or_without_a_port(api, host):
    with api.serving() as client:
        response = client.get("/api/health", headers={"host": host})

    assert response.status_code == 200
    assert response.json()["status"] == "OK"


def test_the_allowed_hosts_are_the_settings(api):
    with api.serving(api.settings(allowed_hosts=("localhost",))) as client:
        refused = client.get("/api/health", headers={"host": "127.0.0.1"})
        taken = client.get("/api/health", headers={"host": "localhost"})

    assert refused.status_code == 400
    assert taken.status_code == 200


# ---- A body over the limit ----


def test_a_body_over_the_limit_is_refused_before_the_app_runs_and_the_engine_is_never_called(
    api,
):
    api.engine = ScriptedEngine(AN_ANSWER)

    with api.serving() as client:
        response = client.post(
            "/api/answers", content=b"x" * (3 * 1024 * 1024), headers=JSON
        )

    assert response.status_code == 413
    assert response.json() == TOO_LARGE
    assert api.engine.calls == []


@pytest.mark.parametrize(
    "content",
    [b"x" * (BODY_LIMIT + 1), iter([b"x" * (BODY_LIMIT + 1)])],
    ids=["a size declared over the limit", "no size declared"],
)
def test_a_foreign_host_is_refused_before_the_size_of_the_body_is_looked_at(
    api, content
):
    api.engine = ScriptedEngine(AN_ANSWER)

    with api.serving() as client:
        response = client.post(
            "/api/answers", content=content, headers=JSON | {"host": "evil.example"}
        )

    assert response.json() == REFUSED_HOST  # and not TOO_LARGE
    assert api.engine.calls == []


@pytest.mark.parametrize(
    "method, path, sent",
    [
        ("get", "/api/health", {}),
        ("get", "/api/nope", {}),
        ("post", "/api/answers", {"headers": {"content-type": "text/plain"}}),
    ],
    ids=["health", "an unknown path", "the ask path, not as JSON"],
)
def test_a_body_over_the_limit_is_refused_whatever_the_path_or_the_content_type(
    api, method, path, sent
):
    body = {"content": b"x" * (BODY_LIMIT + 1)} | sent

    with api.serving() as client:
        response = client.request(method, path, **body)  # a GET carries a body too

    assert (
        response.status_code == 413
    )  # routing never ran: an unknown path is not a 404
    assert response.json() == TOO_LARGE


def test_a_body_of_exactly_the_limit_goes_in_and_one_byte_more_is_refused(api):
    with api.serving() as client:
        taken = client.post("/api/answers", content=b"x" * BODY_LIMIT, headers=JSON)
        refused = client.post(
            "/api/answers", content=b"x" * (BODY_LIMIT + 1), headers=JSON
        )

    assert (
        envelope(taken)["code"] == "VALIDATION_ERROR"
    )  # read whole: 64 KiB of x is not JSON
    assert refused.status_code == 413


def test_the_body_limit_is_the_settings_at_the_door_and_on_the_route(api):
    api.engine = ScriptedEngine(AN_ANSWER)
    # A valid request of exactly 100 bytes; JSON lets blank follow the value.
    question = json.dumps(QUESTION).ljust(100).encode()

    with api.serving(api.settings(max_body_bytes=100)) as client:
        at_the_door = client.post("/api/answers", content=b"x" * 101, headers=JSON)
        on_the_route = client.post(
            "/api/answers", content=iter([b"x" * 101]), headers=JSON
        )
        read_whole = client.post("/api/answers", content=iter([question]), headers=JSON)
        taken = client.post("/api/answers", json=QUESTION)

    assert at_the_door.json() == TOO_LARGE
    assert on_the_route.json() == TOO_LARGE  # the envelope and not a plain-text 413
    assert read_whole.status_code == 200  # the count lets exactly the limit through
    assert taken.status_code == 200
    assert api.engine.calls == [QUESTION["question"]] * 2


@pytest.mark.parametrize(
    "value, size",
    [
        (b"65537", 65537),
        (b"0", 0),
        (None, None),
        (b"", None),
        (b"not-a-number", None),
        (b"-5", None),
        (b"1_000", None),
        (b"9" * 5000, None),
    ],
    ids=[
        "a count",
        "an empty body",
        "no header",
        "nothing in the header",
        "not a count",
        "below zero",
        "a digit separator",
        "more digits than int() reads",
    ],
)
def test_the_declared_size_is_a_count_of_bytes_or_nothing(value, size):
    headers = [] if value is None else [(b"content-length", value)]

    assert body_size_declared({"headers": headers}) == size


# ---- The security headers ----

A_REFUSAL = Answer(
    True,
    "Your history does not contain an answer to this.",
    (),
    RefusalReason.NOT_IN_HISTORY,
)
RESPONSES = [
    ("an answer", AN_ANSWER, "post", "/api/answers", {"json": QUESTION}, 200),
    ("a refusal", A_REFUSAL, "post", "/api/answers", {"json": QUESTION}, 200),
    ("health", None, "get", "/api/health", {}, 200),
    ("a 404", None, "get", "/api/nope", {}, 404),
    ("a 405", None, "post", "/api/health", {}, 405),
    ("a 422", None, "post", "/api/answers", {"json": {}}, 422),
    (
        "a 415",
        None,
        "post",
        "/api/answers",
        {"content": "{}", "headers": {"content-type": "text/plain"}},
        415,
    ),
    ("a 400", None, "get", "/api/health", {"headers": {"host": "evil.example"}}, 400),
    (
        "a 413, refused at the door",
        None,
        "post",
        "/api/answers",
        {"content": b"x" * (BODY_LIMIT + 1), "headers": JSON},
        413,
    ),
    (
        "a 413, counted on the route",
        None,
        "post",
        "/api/answers",
        {"content": iter([b"x" * (BODY_LIMIT + 1)]), "headers": JSON},
        413,
    ),
    ("a 504", AskTimeout(), "post", "/api/answers", {"json": QUESTION}, 504),
    ("a 503", A_GRAPH_ERROR, "post", "/api/answers", {"json": QUESTION}, 503),
    ("a 500", RuntimeError("marker"), "post", "/api/answers", {"json": QUESTION}, 500),
]


@pytest.mark.parametrize(
    "outcome, method, path, sent, status",
    [row[1:] for row in RESPONSES],
    ids=[row[0] for row in RESPONSES],
)
def test_every_response_carries_the_security_headers_errors_included(
    api, outcome, method, path, sent, status
):
    if outcome is not None:
        api.engine = ScriptedEngine(outcome)

    with api.serving() as client:
        response = getattr(client, method)(path, **sent)

    carrying(response, status)
