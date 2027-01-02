"""Tests for memory_of_you.api.middleware: a foreign Host is refused before routing, and every response carries the security headers."""

import json
import logging

import pytest

from memory_of_you.api.middleware import body_size_declared, host_admitted, is_address
from memory_of_you.ask import Answer, AskTimeout, RefusalReason
from tests.memory_of_you.api.conftest import (
    BODY_LIMIT,
    JSON,
    PAGE,
    QUESTION,
    TOO_LARGE,
    WAV,
    ScriptedEngine,
    envelope,
)
from tests.memory_of_you.api.test_answers import A_GRAPH_ERROR, AN_ANSWER
from tests.memory_of_you.api.test_bind import ADDRESSES, NOT_ADDRESSES
from tests.memory_of_you.api.test_logging import logged, written_by_the_app
from tests.memory_of_you.fakes.speech import FakeFactory, FakeRecognizer
from tests.memory_of_you.speech.fixtures import wav_bytes

REFUSED_HOST = {
    "error": {
        "code": "INVALID_HOST",
        "message": "This server answers only on its own address.",
    }
}

SECURITY_HEADERS = {
    "content-security-policy": "default-src 'self'; script-src 'self'; "
    "style-src 'self'; img-src 'self' data:; media-src 'self' blob:; "
    "connect-src 'self'; base-uri 'self'; form-action 'self'; "
    "frame-ancestors 'none'",
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "strict-origin-when-cross-origin",
    "permissions-policy": "camera=(), microphone=(self), geolocation=()",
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


# ---- The door under the wildcard bind ----

WILDCARD = "0.0.0.0"
THE_ADDRESS = "192.168.1.20"
LOGGER = "memory_of_you.api.middleware"

ADMITTED_UNDER_THE_WILDCARD = [
    ("an address and a port", "192.168.1.20:8000"),
    ("an address alone", THE_ADDRESS),
    ("another address of a network", "10.0.0.2"),
    ("an IPv6 address in brackets", "[fd00::1]:8000"),
    ("an address mapped in IPv6", "[::ffff:192.168.1.20]"),
    ("a listed name in upper case", "LOCALHOST:8000"),
    ("the loopback address and a port", "127.0.0.1:8000"),
    ("the loopback name and a port", "localhost:8000"),
    ("the IPv6 loopback address in brackets", "[::1]:8000"),
]

REFUSED_UNDER_THE_WILDCARD = [
    ("a foreign name", "evil.example"),
    ("a name of the network", "moy.local"),
    ("an address as a prefix of a name", "192.168.1.20.evil.com"),
    ("the loopback address as a prefix of a name", "127.0.0.1.evil.example"),
    ("localhost as a prefix of a name", "localhost.evil.example"),
    ("an address with leading zeros", "192.168.001.020"),
    ("an address with a trailing dot", "192.168.1.20."),
    ("user information after", "127.0.0.1@evil.example"),
    ("user information before an address", "evil.example@192.168.1.20"),
    ("an address and user information", "192.168.1.20@evil.example"),
    ("a bracket never closed", "[::1"),
    ("no host at all", ""),
]


def by(address: str) -> dict[str, str]:
    return {"host": address}


@pytest.mark.parametrize(
    "host",
    [row[1] for row in ADMITTED_UNDER_THE_WILDCARD],
    ids=[row[0] for row in ADMITTED_UNDER_THE_WILDCARD],
)
def test_under_the_wildcard_bind_an_address_host_is_admitted_with_the_token(api, host):
    with api.serving(api.settings(serve_host=WILDCARD)) as client:
        response = client.get("/api/health", headers=by(host))

    assert response.status_code == 200
    assert response.json()["status"] == "OK"


@pytest.mark.parametrize(
    "host",
    [row[1] for row in REFUSED_UNDER_THE_WILDCARD],
    ids=[row[0] for row in REFUSED_UNDER_THE_WILDCARD],
)
def test_under_the_wildcard_bind_a_name_that_is_not_listed_is_refused_and_the_engine_is_never_called(
    api, host
):
    api.engine = ScriptedEngine(AN_ANSWER)

    with api.serving(api.settings(serve_host=WILDCARD)) as client:
        response = client.post("/api/answers", json=QUESTION, headers=by(host))

    assert response.status_code == 400
    assert response.json() == REFUSED_HOST
    carrying(response, 400)
    assert api.engine.calls == []


@pytest.mark.parametrize(
    "method, path",
    [
        ("get", "/api/health"),
        ("get", "/"),
        ("post", "/api/token"),
        ("post", "/api/answers"),
        ("get", "/api/nope"),
    ],
    ids=[
        "health",
        "the page",
        "the one address that needs no token",
        "the ask path",
        "an unknown path",
    ],
)
def test_under_the_wildcard_bind_a_foreign_name_is_refused_whatever_the_path(
    api, method, path
):
    api.build_the_page()

    with api.serving(api.settings(serve_host=WILDCARD), without_token=True) as client:
        response = getattr(client, method)(path, headers=by("evil.example"))

    assert response.status_code == 400  # routing never ran: not a 401 nor a 404
    assert response.json() == REFUSED_HOST


def test_under_the_wildcard_bind_a_listed_name_goes_in_and_one_that_is_not_is_refused(
    api,
):
    settings = api.settings(
        serve_host=WILDCARD, allowed_hosts=("localhost", "moy.local")
    )

    with api.serving(settings) as client:
        listed = client.get("/api/health", headers=by("moy.local:8000"))
        foreign = client.get("/api/health", headers=by("evil.example"))

    assert listed.status_code == 200
    assert foreign.status_code == 400


def test_under_the_wildcard_bind_the_request_log_of_a_refused_host_holds_no_address(
    api, caplog
):
    api.engine = ScriptedEngine(AN_ANSWER)
    hosts = [row[1] for row in REFUSED_UNDER_THE_WILDCARD]

    with (
        caplog.at_level(logging.DEBUG),
        api.serving(api.settings(serve_host=WILDCARD)) as client,
    ):
        for host in hosts:
            client.get("/api/health", headers=by(host))
        client.get("/api/health", headers=by(THE_ADDRESS))

    assert [
        (line["method"], line["path"], line["status"]) for line in logged(caplog)
    ] == [("GET", "/api/health", "400")] * len(hosts) + [("GET", "/api/health", "200")]
    said = "\n".join(record.getMessage() for record in written_by_the_app(caplog))
    # The empty host is in any text, so it is left out of this count.
    for host in filter(None, hosts + [THE_ADDRESS]):
        assert (
            host not in said
        )  # the method, the path, the status and the duration alone


@pytest.mark.parametrize(
    "serve_host",
    ["127.0.0.1", "localhost", "::1"],
    ids=["the default", "the name", "the IPv6 address"],
)
def test_under_a_loopback_bind_an_address_is_refused_and_the_three_names_admitted_as_before(
    api, serve_host
):
    with api.serving(api.settings(serve_host=serve_host)) as client:
        refused = [
            client.get("/api/health", headers=by(host)).status_code
            for host in ("192.168.1.20:8000", WILDCARD)
        ]
        admitted = [
            client.get("/api/health", headers=by(host)).status_code
            for host in ("127.0.0.1:8000", "localhost:8000", "[::1]:8000")
        ]

    assert refused == [400, 400]
    assert admitted == [200, 200, 200]


def test_under_the_wildcard_bind_with_a_build_present_the_page_follows_the_host(
    api,
):
    api.build_the_page()

    with api.serving(api.settings(serve_host=WILDCARD), without_token=True) as client:
        by_address = client.get("/", headers=by("192.168.1.20:8000"))
        by_name = client.get("/", headers=by("evil.example"))

    assert by_address.status_code == 200
    assert PAGE in by_address.text
    assert by_name.status_code == 400
    assert by_name.json() == REFUSED_HOST
    assert PAGE not in by_name.text


# ---- The limit of the path ----


A_WAV = wav_bytes(frames=b"\x01\x00\x02\x00")


def named_files(api):
    """Three model files beside the test's data directory, and the settings that name them."""
    models = api.data_dir / "models"
    models.mkdir(exist_ok=True)
    encoder = models / "base-encoder.int8.onnx"
    decoder = models / "base-decoder.int8.onnx"
    tokens = models / "base-tokens.txt"
    for path in (encoder, decoder, tokens):
        path.write_bytes(b"")
    return api.settings(
        speech_encoder=encoder, speech_decoder=decoder, speech_tokens=tokens
    )


def test_the_audio_route_takes_the_door_at_its_own_limit_and_the_rest_at_theirs(api):
    with api.serving() as client:
        audio = client.post(
            "/api/transcriptions", content=b"x" * (3 * 1024 * 1024), headers=WAV
        )
        answers = client.post(
            "/api/answers", content=b"x" * (3 * 1024 * 1024), headers=JSON
        )

    assert audio.status_code == 413
    assert audio.json() == TOO_LARGE
    assert answers.status_code == 413
    assert answers.json() == TOO_LARGE


def test_a_size_between_the_two_limits_passes_the_door_on_the_audio_route_only(api):
    with api.serving() as client:
        audio = client.post(
            "/api/transcriptions", content=b"x" * (1024 * 1024), headers=WAV
        )
        answers = client.post(
            "/api/answers", content=b"x" * (1024 * 1024), headers=JSON
        )
        health = client.request("get", "/api/health", content=b"x" * (1024 * 1024))
        unknown = client.post("/api/nope", content=b"x" * (1024 * 1024), headers=WAV)

    # The route answered, so the door let the body in: speech is off here,
    # and the route says so before it reads a sample.
    assert envelope(audio) == {
        "code": "SPEECH_NOT_CONFIGURED",
        "message": "Speech recognition is not set up. The server log says what is missing.",
    }
    for refused in (answers, health, unknown):
        assert refused.status_code == 413
        assert refused.json() == TOO_LARGE


def test_a_slash_on_the_audio_route_keeps_the_limit_of_every_other_path(api):
    with api.serving() as client:
        response = client.post(
            "/api/transcriptions/", content=b"x" * (BODY_LIMIT + 1), headers=WAV
        )

    assert response.status_code == 413  # refused at the door at 64 KiB
    assert response.json() == TOO_LARGE


def test_the_audio_route_keeps_its_own_limit_read_from_the_settings(api):
    with api.serving(api.settings(speech_max_bytes=100)) as client:
        at_the_door = client.post(
            "/api/transcriptions", content=b"x" * 101, headers=WAV
        )
        streamed = client.post(
            "/api/transcriptions", content=iter([b"x" * 101]), headers=WAV
        )
        answers = client.post("/api/answers", content=b"x" * 101, headers=JSON)

    assert at_the_door.status_code == 413  # at the door
    assert at_the_door.json() == TOO_LARGE
    assert streamed.status_code == 413  # from the route's count
    assert streamed.json() == TOO_LARGE
    assert (
        envelope(answers)["code"] == "VALIDATION_ERROR"
    )  # /api/answers keeps its own limit, read whole


def test_a_refusal_at_the_door_on_the_audio_route_is_one_line_of_the_request_log(
    api, caplog
):
    with (
        caplog.at_level(logging.INFO, logger="memory_of_you.api.middleware"),
        api.serving() as client,
    ):
        response = client.post(
            "/api/transcriptions", content=b"x" * (3 * 1024 * 1024), headers=WAV
        )

    assert response.status_code == 413
    (line,) = logged(caplog)
    assert line["method"] == "POST"
    assert line["path"] == "/api/transcriptions"
    assert line["status"] == "413"


def test_the_audio_route_answers_with_the_security_headers_whatever_the_status(api):
    api.recognizer = FakeFactory(FakeRecognizer())
    ready = named_files(api)

    with api.serving(ready) as client:
        taken = client.post("/api/transcriptions", content=A_WAV, headers=WAV)
        refused_type = client.post(
            "/api/transcriptions", content=A_WAV, headers={"content-type": "text/plain"}
        )
        broken = client.post("/api/transcriptions", content=b"junk", headers=WAV)
    with api.serving() as client:
        off = client.post("/api/transcriptions", content=A_WAV, headers=WAV)

    carrying(taken, 200)
    carrying(refused_type, 415)
    carrying(broken, 422)
    carrying(off, 503)


# ---- The two functions of the host check ----


@pytest.mark.parametrize(
    "text", [row[0] for row in ADDRESSES], ids=[row[1] for row in ADDRESSES]
)
def test_is_address_reads_what_the_address_library_reads(text):
    assert is_address(text) is True


@pytest.mark.parametrize(
    "text", [row[0] for row in NOT_ADDRESSES], ids=[row[1] for row in NOT_ADDRESSES]
)
def test_is_address_refuses_what_the_address_library_refuses(text):
    assert is_address(text) is False


LOOPBACK_NAMES = frozenset({"127.0.0.1", "localhost", "::1"})
ADMITTED = [
    ("a listed name", "localhost", False, True),
    ("a listed name, under the wildcard", "localhost", True, True),
    ("an address, under the wildcard", THE_ADDRESS, True, True),
    ("the wildcard itself, under the wildcard", WILDCARD, True, True),
    ("an address, under a loopback bind", THE_ADDRESS, False, False),
    ("the wildcard itself, under a loopback bind", WILDCARD, False, False),
    ("a foreign name, under a loopback bind", "evil.example", False, False),
    ("a foreign name, under the wildcard", "evil.example", True, False),
    ("a name that mimics an address, under the wildcard", "192.168.1.20.", True, False),
    ("the empty host, under a loopback bind", "", False, False),
    ("the empty host, under the wildcard", "", True, False),
]


@pytest.mark.parametrize(
    "host, any_address, expected",
    [row[1:] for row in ADMITTED],
    ids=[row[0] for row in ADMITTED],
)
def test_host_admitted_takes_a_listed_name_or_under_the_wildcard_an_address(
    host, any_address, expected
):
    assert host_admitted(host, LOOPBACK_NAMES, any_address) is expected
