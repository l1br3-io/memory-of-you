"""Tests for the request log of memory_of_you.api.middleware: one line a request, and never a header value or a body."""

import logging
import re

import pytest

from tests.memory_of_you.api.conftest import (
    BODY_LIMIT,
    JSON,
    QUESTION,
    ScriptedEngine,
)
from tests.memory_of_you.api.test_answers import AN_ANSWER

LOGGER = "memory_of_you.api.middleware"
MARKER = "marker-7f3a"
LINE = re.compile(
    r"api\.request method=(?P<method>[A-Z]+) path=(?P<path>\S+) "
    r"status=(?P<status>\d{3}) seconds=(?P<seconds>\d+\.\d{3})"
)


def logged(caplog) -> list[dict]:
    """What the middleware logged, each record as the fields of its line; a record that is not such a line fails here."""
    lines = [record.getMessage() for record in caplog.records if record.name == LOGGER]
    fields = []
    for line in lines:
        match = LINE.fullmatch(line)
        assert match is not None, line
        fields.append(match.groupdict())
    return fields


def written_by_the_app(caplog) -> list[logging.LogRecord]:
    """What this app's own loggers wrote.

    The test client's library writes a record of its own for each request, the
    URL with its query in it. That record is the client's and not the app's.
    """
    return [
        record for record in caplog.records if record.name.startswith("memory_of_you")
    ]


# ---- One line a request ----


def test_health_is_one_line_of_method_path_status_and_duration(api, caplog):
    with caplog.at_level(logging.INFO, logger=LOGGER), api.serving() as client:
        client.get("/api/health")

    (line,) = logged(caplog)
    assert line["method"] == "GET"
    assert line["path"] == "/api/health"
    assert line["status"] == "200"
    assert float(line["seconds"]) >= 0


def test_each_kind_of_answer_is_one_line_with_its_status(api, caplog):
    api.engine = ScriptedEngine(RuntimeError(MARKER))

    with caplog.at_level(logging.INFO, logger=LOGGER), api.serving() as client:
        client.post("/api/answers", json=QUESTION)
        client.post("/api/answers", content=b"x" * (BODY_LIMIT + 1), headers=JSON)
        client.get("/api/nope")
        client.get("/api/health", headers={"host": "evil.example"})
        client.post("/api/health")

    assert [
        (line["method"], line["path"], line["status"]) for line in logged(caplog)
    ] == [
        ("POST", "/api/answers", "500"),
        ("POST", "/api/answers", "413"),
        ("GET", "/api/nope", "404"),
        ("GET", "/api/health", "400"),
        ("POST", "/api/health", "405"),
    ]


def test_the_path_is_logged_without_its_query(api, caplog):
    with caplog.at_level(logging.INFO, logger=LOGGER), api.serving() as client:
        client.get(f"/api/nope?question={MARKER}&page=2")

    (line,) = logged(caplog)
    assert line["path"] == "/api/nope"


@pytest.mark.parametrize(
    "break_", ["%0A", "%0D"], ids=["a line break", "a carriage return"]
)
def test_a_line_break_sent_in_the_path_does_not_make_a_second_line(api, caplog, break_):
    # What any page the owner has open can ask for: a path that ends in a line
    # the owner could take for one of the app's own.
    forged = f"{break_}2026-12-21%2000:00:00,000%20INFO%20memory_of_you.ask.engine"

    with caplog.at_level(logging.INFO, logger=LOGGER), api.serving() as client:
        client.get(f"/api/nope{forged}")

    (line,) = logged(caplog)  # one line, and the pattern lets no line break through
    assert line["status"] == "404"
    assert line["path"] == (
        "/api/nope"  # as it arrived: encoded, and so with nothing that could end a line
        + f"{break_}2026-12-21%2000%3A00%3A00%2C000%20INFO%20memory_of_you.ask.engine"
    )


# ---- Never a header value or a body ----


def test_a_question_a_query_and_the_headers_appear_in_no_record(api, caplog):
    api.engine = ScriptedEngine(AN_ANSWER)

    # Every logger at its most verbose, the app's included: what is never
    # written at DEBUG is never written at all.
    with caplog.at_level(logging.DEBUG), api.serving() as client:
        client.post(
            f"/api/answers?question={MARKER}",
            json={"question": f"When did {MARKER} move?"},
            headers={
                "x-marker": MARKER,
                "cookie": f"session={MARKER}",
            },
        )

    (line,) = logged(caplog)
    assert line["path"] == "/api/answers"
    assert line["status"] == "200"
    assert not any(
        MARKER in record.getMessage() for record in written_by_the_app(caplog)
    )


@pytest.mark.parametrize(
    "sent, status",
    [
        ({"json": {"question": MARKER * 60}}, "422"),  # 660 characters: over the limit
        ({"content": MARKER.encode() * 6000, "headers": JSON}, "413"),  # over 64 KiB
        (
            {"content": iter([MARKER.encode() * 6000]), "headers": JSON},
            "413",
        ),  # over 64 KiB, with no size declared
        ({"json": {"question": f"When did {MARKER} move?"}}, "500"),
    ],
    ids=[
        "an invalid question",
        "a body over the limit",
        "a body over the limit that declares no size",
        "an exception holding the question",
    ],
)
def test_nothing_of_a_failed_request_appears_in_no_record(api, caplog, sent, status):
    api.engine = ScriptedEngine(ValueError(f"failed on {MARKER}"))

    with caplog.at_level(logging.DEBUG), api.serving() as client:
        client.post("/api/answers", **sent)

    (line,) = logged(caplog)
    assert line["status"] == status
    assert not any(
        MARKER in record.getMessage() for record in written_by_the_app(caplog)
    )


# ---- The start under the wildcard bind ----

APP_LOGGER = "memory_of_you.api.app"
WILDCARD = "0.0.0.0"
THE_WARNING = "api.startup serve=0.0.0.0: other devices reach this server, unencrypted"


def warnings_of_the_app(caplog) -> list[tuple[int, str]]:
    """What the app's own logger wrote at WARNING or above, as level and message."""
    return [
        (record.levelno, record.getMessage())
        for record in caplog.records
        if record.name == APP_LOGGER and record.levelno >= logging.WARNING
    ]


def test_under_the_wildcard_bind_the_start_warns_once_and_no_other_record_is_new(
    api, monkeypatch, caplog
):
    caplog.set_level(logging.DEBUG, logger="memory_of_you")
    monkeypatch.setenv("MOY_ALLOWED_HOSTS", '["marker-7f3a.example"]')

    with api.serving():
        pass
    on_loopback = warnings_of_the_app(caplog)
    caplog.clear()
    with api.serving(api.settings(serve_host=WILDCARD)):
        pass

    under_the_wildcard = warnings_of_the_app(caplog)
    the_one = (logging.WARNING, THE_WARNING)
    assert under_the_wildcard.count(the_one) == 1
    assert [record for record in under_the_wildcard if record != the_one] == on_loopback
    assert the_one not in on_loopback
    assert [
        record.getMessage().count(THE_WARNING) for record in written_by_the_app(caplog)
    ].count(1) == 1  # once in every record of the app's loggers, at any level
    assert "marker-7f3a" not in caplog.text  # no setting and no address in it
    assert str(api.data_dir) not in caplog.text


@pytest.mark.parametrize(
    "serve_host",
    ["127.0.0.1", "localhost", "::1"],
    ids=["the default", "the name", "the IPv6 address"],
)
def test_under_a_loopback_bind_the_start_writes_no_such_warning(
    api, caplog, serve_host
):
    caplog.set_level(logging.DEBUG, logger="memory_of_you")

    with api.serving(api.settings(serve_host=serve_host)):
        pass

    assert not any(THE_WARNING in record.getMessage() for record in caplog.records)


def test_the_warning_comes_right_after_the_process_is_readied_and_before_the_token_is_read(
    api,
):
    class OnTheTimeline(logging.Handler):
        """Puts the warning on the fixture's timeline, between the steps of the lifespan."""

        def emit(self, record: logging.LogRecord) -> None:
            if record.getMessage() == THE_WARNING:
                api.events.append("warning")

    handler = OnTheTimeline()
    logger = logging.getLogger(APP_LOGGER)
    logger.addHandler(handler)
    try:
        with api.serving(api.settings(serve_host=WILDCARD)) as client:
            client.get("/api/health")
    finally:
        logger.removeHandler(handler)

    assert api.events == ["prepare", "warning", "data_dir", "token", "open", "close"]
