"""Tests for memory_of_you.api.errors: every failure has one envelope, and nothing of an exception is in it."""

import logging

import pytest
from fastapi import HTTPException, Request
from fastapi.testclient import TestClient
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route

from memory_of_you.ask import AskError
from tests.memory_of_you.api.conftest import (
    BASE_URL,
    BODY_LIMIT,
    JSON,
    QUESTION,
    TOO_LARGE,
    ScriptedEngine,
    envelope,
)
from tests.memory_of_you.api.test_answers import AN_ANSWER

INTERNAL_ERROR = {
    "code": "INTERNAL_ERROR",
    "message": "The server failed while handling the request.",
}

FAILURES = [
    (
        "a body that is not JSON",
        "post",
        "/api/answers",
        {"content": "{not json", "headers": {"content-type": "application/json"}},
        422,
        "VALIDATION_ERROR",
    ),
    (
        "a missing question",
        "post",
        "/api/answers",
        {"json": {}},
        422,
        "VALIDATION_ERROR",
    ),
    (
        "a blank question",
        "post",
        "/api/answers",
        {"json": {"question": ""}},
        422,
        "VALIDATION_ERROR",
    ),
    (
        "a question of 501 characters",
        "post",
        "/api/answers",
        {"json": {"question": "x" * 501}},
        422,
        "VALIDATION_ERROR",
    ),
    (
        "a question that is not text",
        "post",
        "/api/answers",
        {"json": {"question": 5}},
        422,
        "VALIDATION_ERROR",
    ),
    (
        "a body over the limit",
        "post",
        "/api/answers",
        {"content": b"x" * (BODY_LIMIT + 1), "headers": JSON},
        413,
        "PAYLOAD_TOO_LARGE",
    ),
    ("an unknown route", "get", "/api/nope", {}, 404, "NOT_FOUND"),
    (
        "a known path, wrong method",
        "post",
        "/api/health",
        {},
        405,
        "METHOD_NOT_ALLOWED",
    ),
    ("the ask path, read", "get", "/api/answers", {}, 405, "METHOD_NOT_ALLOWED"),
]


# ---- The first test of the area ----


def test_an_exception_in_the_engine_reaches_the_response_as_neither_its_text_nor_a_traceback(
    api,
):
    api.engine = ScriptedEngine(RuntimeError("marker"))

    with api.serving() as client:
        response = client.post("/api/answers", json=QUESTION)

    assert response.status_code == 500
    assert response.json() == {"error": INTERNAL_ERROR}
    assert "marker" not in response.text
    assert "RuntimeError" not in response.text
    assert "Traceback" not in response.text


def test_the_exception_leaves_its_text_out_of_the_log_too(api, caplog):
    api.engine = ScriptedEngine(RuntimeError("marker"))

    with caplog.at_level(logging.DEBUG), api.serving() as client:
        client.post("/api/answers", json=QUESTION)

    lines = [record.getMessage() for record in caplog.records]
    assert any(
        "RuntimeError" in line for line in lines
    )  # the failure is named by its class
    assert not any("marker" in line for line in lines)
    assert not any(
        record.exc_info for record in caplog.records
    )  # and no traceback rides along


@pytest.mark.parametrize(
    "failure",
    [
        RuntimeError("marker"),
        ValueError("/home/owner/chat-export/result.json"),
        KeyError("marker"),
        AskError("ANSWER_FAILED", "Could not answer (marker).", "marker"),
    ],
    ids=["RuntimeError", "ValueError", "KeyError", "AskError"],
)
def test_any_other_exception_is_the_same_500(api, failure):
    api.engine = ScriptedEngine(failure)

    with api.serving() as client:
        response = client.post("/api/answers", json=QUESTION)

    assert response.status_code == 500
    assert response.json() == {"error": INTERNAL_ERROR}


# ---- One shape ----


@pytest.mark.parametrize(
    "method, path, sent, status, code",
    [failure[1:] for failure in FAILURES],
    ids=[failure[0] for failure in FAILURES],
)
def test_every_failure_has_the_one_envelope(api, method, path, sent, status, code):
    with api.serving() as client:
        response = getattr(client, method)(path, **sent)

    assert response.status_code == status
    error = envelope(response)
    assert error["code"] == code
    assert error["message"]  # a message is always there


@pytest.mark.parametrize(
    "sent, echoed",
    [
        (
            {
                "content": "{not json marker",
                "headers": {"content-type": "application/json"},
            },
            "not json marker",
        ),
        ({"json": {"question": "marker " * 100}}, "marker"),
    ],
    ids=["a body that is not JSON", "a question that is too long"],
)
def test_nothing_of_an_invalid_request_is_repeated_in_the_response(api, sent, echoed):
    with api.serving() as client:
        response = client.post("/api/answers", **sent)

    assert response.status_code == 422
    assert envelope(response)["code"] == "VALIDATION_ERROR"
    assert echoed not in response.text


# ---- A body over the limit that declares no size ----


def test_content_sent_in_chunks_declares_no_size():
    """What the tests of this section stand on: the test client sends content given as an iterator in chunks, with no `Content-Length` for the door to read."""

    def declared(request: Request) -> JSONResponse:
        return JSONResponse(
            {
                "content-length": request.headers.get("content-length"),
                "transfer-encoding": request.headers.get("transfer-encoding"),
            }
        )

    echo = Starlette(routes=[Route("/echo", declared, methods=["POST"])])
    with TestClient(echo, base_url=BASE_URL) as client:
        sent = client.post("/echo", content=iter([b"x" * 10])).json()

    assert sent == {"content-length": None, "transfer-encoding": "chunked"}


@pytest.mark.parametrize(
    "headers",
    [
        JSON,
        {"content-type": "text/plain"},
        {"content-type": "multipart/form-data; boundary=x"},
        {},
    ],
    ids=["as JSON", "not as JSON", "as a form", "with no content type at all"],
)
def test_a_body_that_declares_no_size_is_the_413_envelope_once_over_the_limit(
    api, headers
):
    api.engine = ScriptedEngine(AN_ANSWER)

    with api.serving() as client:
        # The size is known only by counting the bytes as they arrive. The
        # count comes before the content type rule, so the body is too large
        # whatever it claims to be.
        response = client.post(
            "/api/answers", content=iter([b"x" * (BODY_LIMIT + 1)]), headers=headers
        )

    assert response.status_code == 413
    assert response.json() == TOO_LARGE
    assert api.engine.calls == []


def test_a_body_that_declares_less_than_it_holds_is_cut_off_at_the_limit(api):
    api.engine = ScriptedEngine(AN_ANSWER)

    with api.serving() as client:
        # The count trusts no header: the body says ten bytes and holds more
        # than the limit. A server that frames its requests rightly never
        # delivers more than the header says; the count is what holds if one
        # does.
        response = client.post(
            "/api/answers",
            content=b"x" * (BODY_LIMIT + 1),
            headers=JSON | {"content-length": "10"},
        )

    assert response.status_code == 413
    assert response.json() == TOO_LARGE
    assert api.engine.calls == []


def test_a_body_that_declares_no_size_is_read_up_to_the_limit(api):
    with api.serving() as client:
        response = client.post(
            "/api/answers", content=iter([b"x" * BODY_LIMIT]), headers=JSON
        )

    assert envelope(response)["code"] == "VALIDATION_ERROR"  # read whole


def test_the_405_says_which_methods_the_path_answers(api):
    with api.serving() as client:
        response = client.post("/api/health")

    assert response.status_code == 405
    assert envelope(response)["code"] == "METHOD_NOT_ALLOWED"
    assert response.headers["allow"] == "GET"


def test_an_http_status_the_contract_does_not_list_is_an_internal_error(api):
    app = api.build()

    @app.get("/api/teapot")
    async def teapot() -> None:
        raise HTTPException(418)

    with TestClient(app, base_url=BASE_URL) as client:
        response = client.get("/api/teapot")

    assert response.status_code == 500
    assert response.json() == {"error": INTERNAL_ERROR}
