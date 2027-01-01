"""Tests for memory_of_you.api.app: a question comes back as an answer or a refusal, camelCase on the wire, or as the one failure it was."""

import asyncio
import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime
from threading import Event

import pytest

from memory_of_you.api import schemas as api_schemas
from memory_of_you.ask import Answer, AskTimeout, Citation, RefusalReason
from memory_of_you.graph import (
    CloudCompleter,
    CloudError,
    GraphError,
    GraphWithCloud,
)
from memory_of_you.graph import cloud as cloud_module
from memory_of_you.graph.cloud import CloudHealth, CloudSettings
from memory_of_you.ingest import TELEGRAM
from tests.memory_of_you.api.conftest import (
    BODY_LIMIT,
    JSON,
    QUESTION,
    FakeOllama,
    ScriptedEngine,
    envelope,
)
from tests.memory_of_you.fakes.cloud import BASE_URL as CLOUD_BASE_URL
from tests.memory_of_you.fakes.cloud import (
    HOST,
    Draft,
    FakeCompleter,
)
from tests.memory_of_you.fakes.cloud import MODEL as CLOUD_MODEL
from tests.memory_of_you.fakes.graph import Completion
from tests.memory_of_you.fakes.source import SAMPLE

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
    "model": {"kind": "local", "name": "deepseek-r1:7b"},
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
                "source": "telegram",
                "sourceLabel": "Telegram",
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
            "source": "telegram",
            "sourceLabel": "Telegram",
        }
    ]


# ---- The citation's source: its id, and what a person reads for it ----


def test_each_citation_carries_its_source_and_the_registrys_label_for_it(
    api, monkeypatch
):
    monkeypatch.setattr(api_schemas, "KNOWN", (TELEGRAM, SAMPLE))
    api.engine = ScriptedEngine(
        Answer(
            False,
            "In May.",
            (
                replace(A_CITATION),
                replace(
                    A_CITATION,
                    source="sample",
                    chat_name="Trip plans",
                    message_id=3,
                    at=datetime(2024, 5, 3, 9, 0, tzinfo=UTC),
                    sender="me",
                    excerpt="Book the train",
                ),
            ),
            None,
        )
    )

    with api.serving() as client:
        response = client.post("/api/answers", json=QUESTION)

    assert [
        (c["source"], c["sourceLabel"]) for c in response.json()["answer"]["citations"]
    ] == [("telegram", "Telegram"), ("sample", "Sample")]
    # The rest of each citation is as it was.
    assert [
        (c["chatId"], c["messageId"], c["sender"], c["excerpt"])
        for c in response.json()["answer"]["citations"]
    ] == [
        (123, 501, "Anna", "Can you send me the report?"),
        (123, 3, "me", "Book the train"),
    ]


def test_a_source_the_registry_does_not_know_is_its_own_label(api):
    # `files` is the registry's own since local-files; the unknown id is the
    # synthetic source's, known only where a test makes it known.
    api.engine = ScriptedEngine(
        Answer(False, "Rent was paid.", (replace(A_CITATION, source="sample"),), None)
    )

    with api.serving() as client:
        response = client.post("/api/answers", json=QUESTION)

    (citation,) = response.json()["answer"]["citations"]
    assert (citation["source"], citation["sourceLabel"]) == ("sample", "sample")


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


# ---- The cloud: a tick on the question ----

CLOUD_QUESTION = {**QUESTION, "useCloud": True}
APP_LOGGER = "memory_of_you.api.app"
# The table of SPEC-cloud-llm.md, written out here so a change to a message is seen.
CLOUD_CODES = [
    (
        "CLOUD_NOT_CONFIGURED",
        "The cloud model is not set up. The server log says what is missing.",
    ),
    ("CLOUD_KEY_REFUSED", "The cloud model did not accept the key."),
    ("CLOUD_BUSY", "The cloud model is busy. Try again in a moment."),
    (
        "CLOUD_BAD_REQUEST",
        "The cloud model did not take the request. Its settings may not fit it; the server log says the status.",
    ),
    ("CLOUD_UNREACHABLE", "The cloud model could not be reached."),
    ("CLOUD_FAILED", "The cloud model could not answer. The server log says why."),
]
NOT_CONFIGURED = {"error": {"code": CLOUD_CODES[0][0], "message": CLOUD_CODES[0][1]}}


@pytest.mark.parametrize(
    "sent", [QUESTION, {**QUESTION, "useCloud": False}], ids=["left out", "false"]
)
def test_a_request_that_did_not_ask_runs_no_cloud_code(api, sent):
    api.engine = ScriptedEngine(AN_ANSWER)
    api.cloud = FakeCompleter()

    with api.serving() as client:
        before = api.cloud.states  # start-up reads the state once, for its warning
        response = client.post("/api/answers", json=sent)

    assert response.status_code == 200
    assert response.json() == ON_THE_WIRE
    # The request asked neither the state nor a completion, and the engine
    # had the graph as before.
    assert api.cloud.states == before
    assert api.cloud.completions == []
    assert isinstance(api.engine.graphs[0], GraphWithCloud) is False


def test_a_local_question_reads_no_key_looks_up_no_name_and_builds_no_client(
    api, monkeypatch
):
    def no_key(path) -> str:
        raise AssertionError("the key file was read")

    async def no_lookup(host, port):
        raise AssertionError("a name was looked up")

    def no_client(**kwargs):
        raise AssertionError("a client was built")

    monkeypatch.setattr(cloud_module, "AsyncOpenAI", no_client)
    api.engine = ScriptedEngine(AN_ANSWER)
    api.cloud = CloudCompleter(
        CloudSettings(
            data_dir=api.data_dir,
            cloud_llm_base_url=CLOUD_BASE_URL,
            cloud_llm_model=CLOUD_MODEL,
        ),
        read_key=no_key,
        resolve=no_lookup,
    )

    with api.serving() as client:
        response = client.post("/api/answers", json=QUESTION)

    assert response.status_code == 200
    assert api.engine.calls == [QUESTION["question"]]


@pytest.mark.parametrize(
    "value",
    ["true", "yes", 1, None],
    ids=["the word true", "yes", "1", "null"],
)
def test_use_cloud_is_a_boolean_and_anything_else_is_refused_before_the_engine(
    api, value
):
    api.engine = ScriptedEngine(AN_ANSWER)
    api.cloud = FakeCompleter()

    with api.serving() as client:
        response = client.post("/api/answers", json={**QUESTION, "useCloud": value})

    assert response.status_code == 422
    assert envelope(response)["code"] == "VALIDATION_ERROR"
    assert api.engine.calls == []


def test_with_the_tick_and_the_cloud_not_ready_the_question_is_a_503_and_the_engine_is_not_called(
    api,
):
    api.engine = ScriptedEngine(AN_ANSWER)
    api.cloud = FakeCompleter(
        health=CloudHealth("NOT_READY", CLOUD_MODEL, HOST, ("key",))
    )

    with api.serving() as client:
        response = client.post("/api/answers", json=CLOUD_QUESTION)

    assert response.status_code == 503
    assert response.json() == NOT_CONFIGURED
    assert response.headers["cache-control"] == "no-store"
    assert api.engine.calls == []
    assert api.cloud.completions == []


def test_with_the_tick_and_the_cloud_ready_the_engine_is_given_the_graph_with_the_cloud(
    api,
):
    api.engine = ScriptedEngine(AN_ANSWER)
    api.cloud = FakeCompleter([Draft(answer="fine")])

    with api.serving() as client:
        response = client.post("/api/answers", json=CLOUD_QUESTION)

    assert response.status_code == 200
    assert response.json() == {
        **ON_THE_WIRE,
        "model": {"kind": "cloud", "name": CLOUD_MODEL},
    }
    # The graph the engine was handed wraps the app's own graph and the
    # completer: a completion through it reaches the completer.
    (graph,) = api.engine.graphs
    assert isinstance(graph, GraphWithCloud)
    assert asyncio.run(graph.complete_json([("user", "q")], Draft)) == Draft(
        answer="fine"
    )
    assert api.cloud.completions == [Completion((("user", "q"),), Draft, None, 1024)]


@pytest.mark.parametrize(
    ("code", "message"), CLOUD_CODES, ids=[code for code, _ in CLOUD_CODES]
)
def test_each_cloud_failure_is_its_own_503_with_the_tables_message_and_no_store(
    api, code, message
):
    api.engine = ScriptedEngine(CloudError(code, "MARKER-cause-7b1c", 500))
    api.cloud = FakeCompleter()

    with api.serving() as client:
        response = client.post("/api/answers", json=CLOUD_QUESTION)

    assert response.status_code == 503
    assert response.json() == {"error": {"code": code, "message": message}}
    assert response.headers["cache-control"] == "no-store"
    assert "MARKER-cause" not in response.text


def test_a_cloud_failure_is_the_clouds_while_ollama_is_down_and_ollama_is_not_checked(
    api,
):
    api.engine = ScriptedEngine(CloudError("CLOUD_BUSY", "RateLimitError", 429))
    api.ollama = FakeOllama(up=False)
    api.cloud = FakeCompleter()

    with api.serving() as client:
        response = client.post("/api/answers", json=CLOUD_QUESTION)

    assert response.status_code == 503
    assert response.json() == {
        "error": {"code": "CLOUD_BUSY", "message": CLOUD_CODES[2][1]}
    }
    assert api.ollama.requests == []


@pytest.mark.parametrize(
    "settings, named",
    [({}, "deepseek-r1:7b"), ({"answer_model": "qwen3:4b"}, "qwen3:4b")],
    ids=["the graph's model", "the answer model"],
)
def test_a_local_answer_names_the_model_that_answered(api, settings, named):
    api.engine = ScriptedEngine(AN_ANSWER)

    with api.serving(api.settings(**settings)) as client:
        response = client.post("/api/answers", json=QUESTION)

    assert response.json()["model"] == {"kind": "local", "name": named}


def test_a_question_that_finds_the_cloud_not_ready_warns_once_per_process(api, caplog):
    caplog.set_level(logging.WARNING)
    api.engine = ScriptedEngine(AN_ANSWER)
    api.cloud = FakeCompleter()

    with api.serving() as client:
        # Ready at start-up; the key file is gone by the time a question asks.
        api.cloud.health = CloudHealth("NOT_READY", CLOUD_MODEL, HOST, ("key",))
        for _ in range(2):
            response = client.post("/api/answers", json=CLOUD_QUESTION)
            assert response.status_code == 503

    lines = [
        record.getMessage()
        for record in caplog.records
        if record.name == APP_LOGGER and "cloud" in record.getMessage()
    ]
    # The same line as at start-up, under its own event.
    assert lines == ["api.cloud_not_ready cloud=NOT_READY missing=key"]
    assert CLOUD_MODEL not in caplog.text
