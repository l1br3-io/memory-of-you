"""Tests for memory_of_you.api.app: a question comes back as an answer or a refusal, camelCase on the wire, or as the one failure it was."""

import asyncio
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Event

import pytest

from memory_of_you.ask import Answer, AskTimeout, Citation, RefusalReason
from memory_of_you.graph import GraphError
from tests.memory_of_you.api.conftest import (
    BODY_LIMIT,
    JSON,
    QUESTION,
    FakeOllama,
    ScriptedEngine,
    envelope,
)

BODY = json.dumps(QUESTION)
A_CITATION = Citation(
    chat_id=123,
    chat_name="Work group",
    message_id=501,
    at=datetime(2024, 3, 5, 14, 2, 11, tzinfo=UTC),
    sender="Anna",
    excerpt="Can you send me the report?",
)
AN_ANSWER = Answer(
    is_refused=False,
    text="Anna moved to Lisbon in March 2024.",
    citations=(A_CITATION,),
    reason=None,
)
ON_THE_WIRE = {
    "status": "ANSWERED",
    "answer": {
        "text": "Anna moved to Lisbon in March 2024.",
        "citations": [
            {
                "chatId": 123,
                "chatName": "Work group",
                "messageId": 501,
                "sentAt": "2024-03-05T14:02:11Z",
                "sender": "Anna",
                "excerpt": "Can you send me the report?",
            }
        ],
    },
}


def a_refusal(reason: RefusalReason) -> Answer:
    return Answer(True, "Your history does not contain an answer to this.", (), reason)


# ---- The first test of the area ----


def test_a_post_that_is_not_json_never_reaches_the_engine(api):
    api.engine = ScriptedEngine(AN_ANSWER)

    with api.serving() as client:
        response = client.post(
            "/api/answers", content=BODY, headers={"content-type": "text/plain"}
        )

    assert response.status_code == 415
    assert envelope(response)["code"] == "UNSUPPORTED_MEDIA_TYPE"
    assert api.engine.calls == []


@pytest.mark.parametrize(
    "content_type, status",
    [
        ("text/plain", 415),
        ("application/x-www-form-urlencoded", 415),
        ("multipart/form-data", 415),
        ("text/json", 415),
        (None, 415),
        ("application/json", 200),
        ("application/json; charset=utf-8", 200),
    ],
)
def test_only_application_json_is_accepted(api, content_type, status):
    api.engine = ScriptedEngine(AN_ANSWER)
    headers = {} if content_type is None else {"content-type": content_type}

    with api.serving() as client:
        response = client.post("/api/answers", content=BODY, headers=headers)

    assert response.status_code == status
    assert len(api.engine.calls) == (1 if status == 200 else 0)


# ---- The two success shapes ----


def test_a_question_is_answered_with_its_text_and_its_citations(api):
    api.engine = ScriptedEngine(AN_ANSWER)

    with api.serving() as client:
        response = client.post("/api/answers", json=QUESTION)

    assert response.status_code == 200
    assert response.json() == ON_THE_WIRE
    assert api.engine.calls == [QUESTION["question"]]


def test_a_citation_without_a_chat_name_or_a_time_says_so_with_null(api):
    bare = Citation(7, None, 9, None, "me", "Moving in March.")
    api.engine = ScriptedEngine(
        Answer(False, "You moved.", (bare,), None),
    )

    with api.serving() as client:
        response = client.post("/api/answers", json=QUESTION)

    assert response.json()["answer"]["citations"] == [
        {
            "chatId": 7,
            "chatName": None,
            "messageId": 9,
            "sentAt": None,
            "sender": "me",
            "excerpt": "Moving in March.",
        }
    ]


@pytest.mark.parametrize("reason", list(RefusalReason))
def test_a_refusal_names_its_reason_and_its_text(api, reason):
    api.engine = ScriptedEngine(a_refusal(reason))

    with api.serving() as client:
        response = client.post("/api/answers", json=QUESTION)

    assert response.status_code == 200
    assert response.json() == {
        "status": "REFUSED",
        "refusal": {
            "reason": reason.value,
            "text": "Your history does not contain an answer to this.",
        },
    }


# ---- The question is trimmed and bounded ----


def test_the_question_reaches_the_engine_trimmed(api):
    api.engine = ScriptedEngine(AN_ANSWER)

    with api.serving() as client:
        response = client.post(
            "/api/answers", json={"question": "  When did Anna move to Lisbon? \n"}
        )

    assert response.status_code == 200
    assert api.engine.calls == ["When did Anna move to Lisbon?"]


@pytest.mark.parametrize(
    "question",
    ["", "   ", "\n\t", "x" * 501, "x" * 500 + " x"],
    ids=["empty", "blank", "whitespace", "501 characters", "502 with one blank"],
)
def test_a_blank_question_and_a_long_one_are_refused_before_the_engine(api, question):
    with api.serving() as client:
        response = client.post("/api/answers", json={"question": question})

    assert response.status_code == 422
    assert envelope(response)["code"] == "VALIDATION_ERROR"


def test_a_question_of_500_characters_is_taken(api):
    api.engine = ScriptedEngine(AN_ANSWER)

    with api.serving() as client:
        response = client.post("/api/answers", json={"question": " " + "x" * 500 + " "})

    assert response.status_code == 200
    assert api.engine.calls == ["x" * 500]


# ---- Nothing an API route answers is stored ----


@pytest.mark.parametrize(
    "outcome, sent",
    [
        (AN_ANSWER, {"json": QUESTION}),
        (a_refusal(RefusalReason.NOT_IN_HISTORY), {"json": QUESTION}),
    ],
    ids=["an answer", "a refusal"],
)
def test_an_answer_or_a_refusal_is_not_stored(api, outcome, sent):
    api.engine = ScriptedEngine(outcome)

    with api.serving() as client:
        response = client.post("/api/answers", **sent)

    assert response.headers["cache-control"] == "no-store"


def test_health_is_not_stored(api):
    with api.serving() as client:
        response = client.get("/api/health")

    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(
    "method, path, sent",
    [
        ("get", "/api/nope", {}),
        ("post", "/api/health", {}),
        ("post", "/api/answers", {"json": {}}),
        (
            "post",
            "/api/answers",
            {"content": BODY, "headers": {"content-type": "text/plain"}},
        ),
        (
            "post",
            "/api/answers",
            {"content": b"x" * (BODY_LIMIT + 1), "headers": JSON},
        ),
        (
            "post",
            "/api/answers",
            {"content": iter([b"x" * (BODY_LIMIT + 1)]), "headers": JSON},
        ),
    ],
    ids=[
        "a 404 under the API",
        "a 405",
        "a 422",
        "a 415",
        "a 413, refused at the door",
        "a 413, counted on the route",
    ],
)
def test_an_error_under_the_api_is_not_stored(api, method, path, sent):
    with api.serving() as client:
        response = getattr(client, method)(path, **sent)

    assert response.status_code != 200  # each row is an error
    assert response.headers["cache-control"] == "no-store"


def test_a_500_is_not_stored_either(api):
    api.engine = ScriptedEngine(RuntimeError("marker"))

    with api.serving() as client:
        response = client.post("/api/answers", json=QUESTION)

    assert response.status_code == 500
    assert response.headers["cache-control"] == "no-store"


# ---- When the engine fails ----

A_GRAPH_ERROR = GraphError(
    "GRAPH_SEARCH_FAILED", "Searching the graph failed (marker).", "marker"
)
GRAPHS = {
    "code": "GRAPH_UNAVAILABLE",
    "message": "The graph could not answer. The server log says why.",
}


def test_a_question_that_takes_too_long_is_a_504(api):
    api.engine = ScriptedEngine(AskTimeout())

    with api.serving() as client:
        response = client.post("/api/answers", json=QUESTION)

    assert response.status_code == 504
    assert response.json() == {
        "error": {
            "code": "ANSWER_TIMEOUT",
            "message": "The question took too long to answer.",
        }
    }


@pytest.mark.parametrize(
    "ollama, settings, missing",
    [
        (FakeOllama(up=False), {}, "deepseek-r1:7b, nomic-embed-text"),
        (
            FakeOllama(installed=["nomic-embed-text"]),
            {},
            "deepseek-r1:7b",
        ),
        (FakeOllama(), {"answer_model": "qwen3:4b"}, "qwen3:4b"),
    ],
    ids=[
        "Ollama does not answer",
        "a graph model is missing",
        "the answer model is missing",
    ],
)
def test_a_graph_failure_is_ollamas_when_ollama_cannot_answer(
    api, ollama, settings, missing
):
    api.engine = ScriptedEngine(A_GRAPH_ERROR)
    api.ollama = ollama

    with api.serving(api.settings(**settings)) as client:
        response = client.post("/api/answers", json=QUESTION)

    assert response.status_code == 503
    assert response.json() == {
        "error": {
            "code": "OLLAMA_UNREACHABLE",
            "message": f"Ollama cannot answer now. Missing models: {missing}.",
        }
    }
    assert "marker" not in response.text


def test_the_sort_of_a_graph_failure_comes_from_a_live_ollama_check(api):
    api.engine = ScriptedEngine(A_GRAPH_ERROR)
    api.ollama = FakeOllama(installed=["nomic-embed-text"])

    with api.serving(api.settings(answer_model="qwen3:4b")) as client:
        client.post("/api/answers", json=QUESTION)

    asked = api.ollama.check.asked
    assert asked == [
        ("deepseek-r1:7b", "nomic-embed-text", "qwen3:4b")
    ]  # one check, for every model a question needs
    assert (
        len(api.ollama.requests) == 2
    )  # which went to the network twice: version, then tags


def test_a_graph_failure_is_the_graphs_when_ollama_has_every_model(api):
    api.engine = ScriptedEngine(A_GRAPH_ERROR)

    with api.serving() as client:
        response = client.post("/api/answers", json=QUESTION)

    assert response.status_code == 503
    assert response.json() == {"error": GRAPHS}
    assert "marker" not in response.text


def test_a_graph_that_did_not_open_is_the_graphs_and_the_engine_is_not_called(api):
    api.opener.failing = True
    api.engine = ScriptedEngine(AN_ANSWER)

    with api.serving() as client:
        response = client.post("/api/answers", json=QUESTION)

    assert response.status_code == 503
    assert response.json() == {"error": GRAPHS}
    assert api.engine.calls == []


# ---- One answer at a time ----


class HoldingEngine:
    """An engine that holds each call until the test lets it go, and counts how many it held at once."""

    def __init__(self) -> None:
        self.entered = Event()  # set once a call is inside
        self.release = Event()  # the test sets it to let the calls through
        self.calls = 0
        self.held = 0
        self.most_held = 0

    async def __call__(self, question: str, graph, settings) -> Answer:
        self.calls += 1
        self.held += 1
        self.most_held = max(self.most_held, self.held)
        self.entered.set()
        give_up = time.monotonic() + 10  # a failing test must not hang
        while not self.release.is_set() and time.monotonic() < give_up:
            await asyncio.sleep(0.01)
        self.held -= 1
        return AN_ANSWER


def test_a_second_question_waits_for_the_one_being_answered(api):
    engine = HoldingEngine()
    api.engine = engine

    with api.serving() as client, ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(client.post, "/api/answers", json=QUESTION)
        assert engine.entered.wait(5)  # the first question is inside the engine

        second = pool.submit(client.post, "/api/answers", json=QUESTION)
        deadline = time.monotonic() + 0.5
        while engine.calls < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert engine.calls == 1  # the second is still waiting
        assert not second.done()

        engine.release.set()
        assert first.result(timeout=5).status_code == 200
        assert second.result(timeout=5).status_code == 200

    assert engine.calls == 2
    assert engine.most_held == 1


def test_the_engine_is_free_again_after_a_failure(api):
    calls: list[str] = []

    async def fails_once(question: str, graph, settings) -> Answer:
        calls.append(question)
        if len(calls) == 1:
            raise RuntimeError("marker")
        return AN_ANSWER

    api.engine = fails_once

    with api.serving() as client:
        first = client.post("/api/answers", json=QUESTION)
        second = client.post("/api/answers", json=QUESTION)

    assert first.status_code == 500
    assert second.status_code == 200
    assert len(calls) == 2
