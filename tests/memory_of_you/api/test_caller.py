"""Tests for the caller token at the door: a request under `/api` without it is refused before any part of the app runs, and its body is never read."""

import hmac
import json
import logging
from types import SimpleNamespace

import pytest
from starlette.applications import Starlette
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from memory_of_you.api.middleware import Hardening
from memory_of_you.api.token import read_token
from tests.memory_of_you.api.conftest import (
    BASE_URL,
    BODY_LIMIT,
    JSON,
    PAGE,
    QUESTION,
    SCRIPT,
    ScriptedEngine,
    envelope,
)
from tests.memory_of_you.api.test_answers import AN_ANSWER
from tests.memory_of_you.api.test_logging import logged
from tests.memory_of_you.api.test_middleware import carrying

LOGGER = "memory_of_you.api.middleware"
UNAUTHORIZED = "The request carries no valid caller token."
NO_CREDENTIALS = (
    "Bearer"  # the challenge of a request that carried nothing it could use
)
INVALID_TOKEN = 'Bearer error="invalid_token"'
REFUSED_BODY = {"error": {"code": "UNAUTHORIZED", "message": UNAUTHORIZED}}


def bearer(api) -> dict[str, str]:
    """The header of a caller that holds the token."""
    return {"authorization": f"Bearer {read_token(api.data_dir)}"}


def refused(response, challenge: str) -> None:
    """Check that `response` is the door's 401: the envelope and nothing more, `no-store`, the challenge, and the security headers."""
    assert response.status_code == 401
    assert response.json() == REFUSED_BODY
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["www-authenticate"] == challenge
    carrying(response, 401)


def an_app_that_ran(ran: list[str]):
    """The app behind the door, in place of the real one: it answers 200 and records each path it was asked for."""

    async def behind_the_door(scope, receive, send) -> None:
        ran.append(scope["path"])
        await PlainTextResponse("the app ran")(scope, receive, send)

    return behind_the_door


class CountedBody:
    """A body in chunks that counts how many were pulled off it, which happens only as the server reads it."""

    def __init__(self, *chunks: bytes) -> None:
        self.chunks = chunks
        self.pulled = 0

    def __iter__(self):
        for chunk in self.chunks:
            self.pulled += 1
            yield chunk


# ---- The premises the door's tests stand on ----


def the_authorization(request):
    return JSONResponse(request.headers.getlist("authorization"))


ECHO = Starlette(routes=[Route("/", the_authorization)])


@pytest.mark.parametrize(
    "headers, echoed",
    [
        ({}, []),
        ({"authorization": "Bearer marker-7f3a"}, ["Bearer marker-7f3a"]),
        ({"AUTHORIZATION": "bearer Marker-7f3A"}, ["bearer Marker-7f3A"]),
        ({"authorization": ""}, [""]),
        (
            [("authorization", "Bearer one"), ("authorization", "Bearer two")],
            ["Bearer one", "Bearer two"],
        ),
    ],
    ids=[
        "no header",
        "one header",
        "another case, in the name and the value",
        "an empty header",
        "two headers",
    ],
)
def test_the_test_client_passes_an_authorization_header_through_as_it_was_given(
    headers, echoed
):
    with TestClient(ECHO, base_url=BASE_URL) as client:
        response = client.get("/", headers=headers)

    assert response.json() == echoed


def test_a_header_given_with_a_request_replaces_the_one_the_client_carries():
    with TestClient(
        ECHO, base_url=BASE_URL, headers={"Authorization": "Bearer default"}
    ) as client:
        own = client.get("/")
        given = client.get("/", headers={"authorization": "Bearer given"})

    assert own.json() == ["Bearer default"]
    assert given.json() == ["Bearer given"]


def test_a_401_made_at_the_door_leaves_through_hardening_whole_and_is_one_line_in_the_log(
    caplog,
):
    ran: list[str] = []
    door = Hardening(
        an_app_that_ran(ran), ("127.0.0.1",), BODY_LIMIT, SimpleNamespace(token=None)
    )

    # The door has no start-up of its own, so its client starts none: the
    # app behind it is asked for requests alone.
    client = TestClient(door, base_url=BASE_URL)
    with caplog.at_level(logging.INFO, logger=LOGGER):
        response = client.get("/api/anything", headers={"authorization": "Bearer x"})

    assert response.json() == REFUSED_BODY
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["www-authenticate"] == INVALID_TOKEN
    carrying(response, 401)
    (line,) = logged(caplog)
    assert (line["method"], line["path"], line["status"]) == (
        "GET",
        "/api/anything",
        "401",
    )
    assert ran == []


# ---- The first test of the area ----


def test_health_with_no_authorization_is_the_401_with_the_bare_challenge(api):
    with api.serving(without_token=True) as client:
        response = client.get("/api/health")

    refused(response, NO_CREDENTIALS)


# ---- The body is never read ----


def test_a_body_sent_with_no_token_is_never_read_and_the_engine_is_never_called(api):
    api.engine = ScriptedEngine(AN_ANSWER)

    with api.serving(without_token=True) as client:
        read = CountedBody(json.dumps(QUESTION).encode())
        taken = client.post("/api/answers", content=read, headers=JSON | bearer(api))
        unread = CountedBody(b"x" * (3 * 1024))
        response = client.post("/api/answers", content=unread, headers=JSON)

    assert taken.status_code == 200
    assert read.pulled == 1  # the count shows a body the route reads
    refused(response, NO_CREDENTIALS)
    assert unread.pulled == 0  # and one the door leaves closed
    assert api.engine.calls == [QUESTION["question"]]


# ---- The challenge differs ----


NOT_THE_TOKEN = [
    ("a wrong token", lambda token: "x" * 43),
    ("one of another length", lambda token: token[:20]),
    ("the token with one character more", lambda token: token + "x"),
    ("the token with its last character changed", lambda token: token[:-1] + "y"),
]


@pytest.mark.parametrize(
    "make", [row[1] for row in NOT_THE_TOKEN], ids=[row[0] for row in NOT_THE_TOKEN]
)
def test_credentials_under_bearer_that_are_not_the_token_get_invalid_token(api, make):
    with api.serving(without_token=True) as client:
        wrong = make(read_token(api.data_dir))
        response = client.get(
            "/api/health", headers={"authorization": f"Bearer {wrong}"}
        )

    refused(response, INVALID_TOKEN)


NOT_USABLE = [
    ("the token under Basic", lambda token: f"Basic {token}"),
    ("a header with no space", lambda token: f"Bearer{token}"),
    ("only the scheme", lambda token: "Bearer"),
    ("empty credentials", lambda token: "Bearer "),
    ("nothing after the scheme but spaces", lambda token: "Bearer    "),
]


@pytest.mark.parametrize(
    "header", [row[1] for row in NOT_USABLE], ids=[row[0] for row in NOT_USABLE]
)
def test_credentials_it_could_not_use_get_the_bare_challenge_whatever_the_token(
    api, header
):
    with api.serving(without_token=True) as client:
        given = header(read_token(api.data_dir))
        response = client.get("/api/health", headers={"authorization": given})

    refused(response, NO_CREDENTIALS)


def test_two_authorization_headers_get_the_bare_challenge_even_when_one_is_the_token(
    api,
):
    with api.serving(without_token=True) as client:
        (value,) = bearer(api).values()
        response = client.get(
            "/api/health",
            headers=[("authorization", value), ("authorization", value)],
        )

    refused(response, NO_CREDENTIALS)


# ---- Which paths are asked ----


def test_an_unknown_path_under_api_is_401_without_the_token_and_the_404_with_it(api):
    with api.serving(without_token=True) as client:
        without = client.get("/api/nothing")
        with_ = client.get("/api/nothing", headers=bearer(api))

    refused(without, NO_CREDENTIALS)
    assert with_.status_code == 404
    assert envelope(with_)["code"] == "NOT_FOUND"


@pytest.mark.parametrize(
    "path",
    ["/api", "/api/", "/api/health/", "/api/nothing", "/api/%68ealth"],
    ids=[
        "api itself",
        "api and a slash",
        "health and a slash",
        "an unknown path",
        "health, its h encoded",
    ],
)
def test_every_path_that_is_or_is_under_api_is_asked(api, path):
    with api.serving(without_token=True) as client:
        response = client.get(path)

    refused(response, NO_CREDENTIALS)


def test_an_encoded_path_answers_what_its_decoding_names_so_the_door_reads_it_decoded(
    api,
):
    with api.serving() as client:
        response = client.get("/api/%68ealth")

    assert response.status_code == 200  # health, though it is written with %68
    assert response.json()["status"] == "OK"


@pytest.mark.parametrize(
    "path", ["/API/health", "/apix/health"], ids=["upper case", "a longer name"]
)
def test_a_path_that_only_looks_like_api_is_not_asked_and_is_not_health(api, path):
    with api.serving(without_token=True) as client:
        response = client.get(path)

    assert response.status_code == 404
    assert envelope(response)["code"] == "NOT_FOUND"


@pytest.mark.parametrize(
    "method, path",
    [
        ("get", "/api/token"),
        ("options", "/api/token"),
        ("put", "/api/token"),
        ("post", "/api/token/"),
        ("post", "/api/tokens"),
    ],
    ids=["GET", "OPTIONS", "PUT", "POST with a slash after", "POST to the plural"],
)
def test_nothing_but_exactly_post_api_token_is_left_open(api, method, path):
    with api.serving(without_token=True) as client:
        response = getattr(client, method)(path)

    refused(response, NO_CREDENTIALS)


def test_with_a_build_present_the_page_and_its_script_are_served_without_a_token(api):
    api.build_the_page()

    with api.serving(without_token=True) as client:
        page = client.get("/")
        script = client.get("/assets/app.js")

    assert page.status_code == 200
    assert PAGE in page.text
    assert script.status_code == 200
    assert script.text == SCRIPT


# ---- The order at the door ----


def test_under_all_three_at_once_a_foreign_host_comes_first_then_the_token_then_the_size(
    api,
):
    api.engine = ScriptedEngine(AN_ANSWER)
    over = b"x" * (BODY_LIMIT + 1)

    with api.serving(without_token=True) as client:
        foreign = client.post(
            "/api/answers", content=over, headers=JSON | {"host": "evil.example"}
        )
        no_token = client.post("/api/answers", content=over, headers=JSON)
        counted = client.post(
            "/api/answers", content=iter([over]), headers=JSON
        )  # no size declared
        too_large = client.post(
            "/api/answers", content=over, headers=JSON | bearer(api)
        )
        foreign_with_token = client.post(
            "/api/answers",
            content=over,
            headers=JSON | bearer(api) | {"host": "evil.example"},
        )

    assert [
        (response.status_code, envelope(response)["code"])
        for response in (foreign, no_token, counted, too_large, foreign_with_token)
    ] == [
        (400, "INVALID_HOST"),
        (401, "UNAUTHORIZED"),
        (401, "UNAUTHORIZED"),  # before the route that counts the bytes
        (413, "PAYLOAD_TOO_LARGE"),
        (400, "INVALID_HOST"),
    ]
    assert api.engine.calls == []


# ---- How the header is read ----


def test_the_token_is_compared_by_hmac_compare_digest_on_bytes(api, monkeypatch):
    seen: list[tuple[object, object]] = []
    real = hmac.compare_digest

    def recording(left, right):
        seen.append((left, right))
        return real(left, right)

    monkeypatch.setattr(hmac, "compare_digest", recording)

    with api.serving(without_token=True) as client:
        token = read_token(api.data_dir)
        assert client.get("/api/health", headers=bearer(api)).status_code == 200

    assert seen == [(token.encode(), token.encode())]


@pytest.mark.parametrize(
    "scheme", ["Bearer", "bearer", "BEARER", "BeArEr"], ids=lambda s: repr(s)
)
def test_the_scheme_bearer_is_accepted_in_any_case(api, scheme):
    with api.serving(without_token=True) as client:
        response = client.get(
            "/api/health",
            headers={"authorization": f"{scheme} {read_token(api.data_dir)}"},
        )

    assert response.status_code == 200


@pytest.mark.parametrize(
    "around",
    ["{token}  ", "   {token}", "  {token}   "],
    ids=["spaces after", "spaces before", "both"],
)
def test_the_credentials_are_trimmed_of_spaces(api, around):
    with api.serving(without_token=True) as client:
        given = around.format(token=read_token(api.data_dir))
        response = client.get(
            "/api/health", headers={"authorization": f"Bearer {given}"}
        )

    assert response.status_code == 200


# ---- The token reaches the door through the object the lifespan fills ----


@pytest.mark.parametrize(
    "headers",
    [{}, {"authorization": "Bearer None"}, {"authorization": "Bearer a-token"}],
    ids=["nothing", "the word None", "what will be the token"],
)
def test_with_no_token_read_every_request_under_api_is_refused_whatever_it_carries(
    headers,
):
    ran: list[str] = []
    door = Hardening(
        an_app_that_ran(ran), ("127.0.0.1",), BODY_LIMIT, SimpleNamespace(token=None)
    )

    response = TestClient(door, base_url=BASE_URL).get("/api/health", headers=headers)

    assert response.status_code == 401
    assert ran == []


def test_the_door_reads_the_token_off_its_holder_at_each_request():
    ran: list[str] = []
    holder = SimpleNamespace(token="first")

    async def then_second(scope, receive, send) -> None:
        ran.append("asked")
        holder.token = "second"  # what a restart would read, between two requests
        await PlainTextResponse("the app ran")(scope, receive, send)

    door = Hardening(then_second, ("127.0.0.1",), BODY_LIMIT, holder)
    client = TestClient(door, base_url=BASE_URL)
    first = client.get("/api/health", headers={"authorization": "Bearer first"})
    second = client.get("/api/health", headers={"authorization": "Bearer first"})
    third = client.get("/api/health", headers={"authorization": "Bearer second"})

    assert first.status_code == 200
    assert second.status_code == 401
    assert third.status_code == 200
    assert ran == ["asked", "asked"]


# ---- Every test's client carries the token ----


def test_a_client_the_fixture_serves_carries_the_token_unless_the_test_says_otherwise(
    api,
):
    with api.serving() as client:
        assert client.headers["authorization"] == bearer(api)["authorization"]
        assert client.get("/api/health").status_code == 200

    with api.serving(without_token=True) as client:
        assert "authorization" not in client.headers
        assert client.get("/api/health").status_code == 401
