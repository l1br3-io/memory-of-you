"""Tests for memory_of_you.api.app: a question comes back as an answer or a refusal, camelCase on the wire."""

import json
from datetime import UTC, datetime

import pytest

from memory_of_you.ask import Answer, Citation, RefusalReason
from tests.memory_of_you.api.conftest import QUESTION, ScriptedEngine, envelope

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
    ],
    ids=["a 404 under the API", "a 405", "a 422", "a 415"],
)
def test_an_error_under_the_api_is_not_stored(api, method, path, sent):
    with api.serving() as client:
        response = getattr(client, method)(path, **sent)

    assert response.headers["cache-control"] == "no-store"


def test_a_500_is_not_stored_either(api):
    api.engine = ScriptedEngine(RuntimeError("marker"))

    with api.serving() as client:
        response = client.post("/api/answers", json=QUESTION)

    assert response.status_code == 500
    assert response.headers["cache-control"] == "no-store"
