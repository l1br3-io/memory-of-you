"""Tests for memory_of_you.api.errors: every failure has one envelope, and nothing of an exception is in it."""

import logging

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from memory_of_you.ask import AskError
from tests.memory_of_you.api.conftest import (
    BASE_URL,
    QUESTION,
    ScriptedEngine,
    envelope,
)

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
