"""The reading route through the app: the text checked before the worker is asked, the envelope on every failure, the request log's one line, and health's `tts`.

The synthesizer behind the app is a fake that says what the test told it,
so no worker is started and nothing is synthesized here. Nothing of the
text or the audio is asserted to appear in any log: the tests that read the
records assert the absence of both.
"""

import logging
import re

import pytest

from memory_of_you.tts.settings import TtsHealth
from memory_of_you.tts.synthesizer import TtsError
from memory_of_you.tts.wav import wrap_pcm16
from tests.memory_of_you.api.conftest import BODY_LIMIT, envelope
from tests.memory_of_you.api.test_caller import CountedBody
from tests.memory_of_you.fakes.tts import FakeSynthesizer

TTS_LOGGER = "memory_of_you.tts.synthesizer"
MIDDLEWARE_LOGGER = "memory_of_you.api.middleware"
AN_AUDIO = wrap_pcm16(b"\x01\x00\x02\x00", 22050)
REQUEST_LOG_LINE = re.compile(
    r"api\.request method=POST path=/api/speech status=\d{3} seconds=\d+\.\d{3}"
)
SENTINEL = "kulapoo-the-word-the-lexicon-lacks"

UNAUTHORIZED = {
    "error": {
        "code": "UNAUTHORIZED",
        "message": "The request carries no valid caller token.",
    }
}


def reading(api, audio=AN_AUDIO, error: Exception | None = None, health=None):
    """The app wired to a synthesizer that says what the test told it."""
    api.synthesizer = FakeSynthesizer(health=health, audio=audio, error=error)
    return api.settings()


def says(health: str) -> TtsHealth:
    return TtsHealth(health, ())


# ---- The ready path ----


def test_a_text_is_read_and_the_wav_comes_back_not_stored(api):
    settings = reading(api)

    with api.serving(settings) as client:
        response = client.post("/api/speech", json={"text": "  the answer  "})

    assert response.status_code == 200
    assert response.content == AN_AUDIO
    assert response.headers["content-type"] == "audio/wav"
    assert response.headers["cache-control"] == "no-store"
    assert api.synthesizer.calls == ["the answer"]


# ---- The text is checked before the worker is asked ----


def test_a_blank_text_is_422_and_the_synthesizer_is_never_called(api):
    settings = reading(api)

    with api.serving(settings) as client:
        response = client.post("/api/speech", json={"text": "   \n  "})

    assert response.status_code == 422
    assert envelope(response) == {
        "code": "VALIDATION_ERROR",
        "message": "The request is not valid.",
    }
    assert api.synthesizer.calls == []


def test_a_text_of_nothing_at_all_is_422(api):
    settings = reading(api)

    with api.serving(settings) as client:
        response = client.post("/api/speech", json={})

    assert response.status_code == 422
    assert api.synthesizer.calls == []


def test_a_text_that_is_not_a_string_is_422(api):
    settings = reading(api)

    with api.serving(settings) as client:
        response = client.post("/api/speech", json={"text": 7})

    assert response.status_code == 422
    assert api.synthesizer.calls == []


@pytest.mark.parametrize(
    "settings_limit, text, status",
    [
        (5, "12345", 200),
        (5, "123456", 422),
        (1000, "😴" * 1000, 200),
        (1000, "😴" * 1001, 422),
    ],
    ids=["at the limit", "one past it", "astral at the limit", "astral one past"],
)
def test_the_length_is_the_handler_s_check_counted_as_python_counts(
    api, settings_limit, text, status
):
    settings = reading(api)
    settings = settings.model_copy(update={"tts_max_chars": settings_limit})

    with api.serving(settings) as client:
        response = client.post("/api/speech", json={"text": text})

    assert response.status_code == status
    assert api.synthesizer.calls == ([text] if status == 200 else [])


def test_a_lone_surrogate_is_422_and_the_synthesizer_is_never_called(api):
    settings = reading(api)

    with api.serving(settings) as client:
        response = client.post(
            "/api/speech",
            content=b'{"text": "\\ud800"}',
            headers={"content-type": "application/json"},
        )

    assert response.status_code == 422
    assert envelope(response)["code"] == "VALIDATION_ERROR"
    assert api.synthesizer.calls == []


# ---- What the synthesizer raises ----


def test_not_configured_is_503_with_its_fixed_message_and_nothing_logged(api, caplog):
    caplog.set_level(logging.WARNING)
    error = TtsError("TTS_NOT_CONFIGURED", "the synthesizer's own words", "")
    settings = reading(api, error=error)

    with api.serving(settings) as client:
        response = client.post("/api/speech", json={"text": SENTINEL})

    assert response.status_code == 503
    assert envelope(response) == {
        "code": "TTS_NOT_CONFIGURED",
        "message": "Reading aloud is not set up. The server log says what is missing.",
    }
    assert [
        record.getMessage() for record in caplog.records if record.name == TTS_LOGGER
    ] == []


def test_failed_is_503_with_its_fixed_message_and_the_cause_in_no_line(api, caplog):
    caplog.set_level(logging.WARNING)
    error = TtsError("TTS_FAILED", "the synthesizer's own words", "TimeoutError")
    settings = reading(api, error=error)

    with api.serving(settings) as client:
        response = client.post("/api/speech", json={"text": SENTINEL})

    assert response.status_code == 503
    assert envelope(response) == {
        "code": "TTS_FAILED",
        "message": "Reading aloud failed. The server log says why.",
    }
    written = "\n".join(record.getMessage() for record in caplog.records)
    assert SENTINEL not in written
    assert "the synthesizer's own words" not in written


# ---- The one content type ----


@pytest.mark.parametrize(
    "content_type", ["text/plain", "audio/wav"], ids=["plain text", "audio"]
)
def test_only_json_is_accepted_and_nothing_else_reaches_the_synthesizer(
    api, content_type
):
    settings = reading(api)

    with api.serving(settings) as client:
        response = client.post(
            "/api/speech",
            content=b"whatever at all",
            headers={"content-type": content_type},
        )

    assert response.status_code == 415
    assert envelope(response) == {
        "code": "UNSUPPORTED_MEDIA_TYPE",
        "message": "Send the request as JSON.",
    }
    assert api.synthesizer.calls == []


def test_a_get_is_405(api):
    settings = reading(api)

    with api.serving(settings) as client:
        response = client.get("/api/speech")

    assert response.status_code == 405


# ---- The door's limit and the route's own count ----


def test_a_body_that_declares_one_byte_past_the_limit_is_refused_at_the_door(api):
    settings = reading(api)
    # A body of the limit and one byte more: its declared size is what the
    # door compares, before any part of the app runs.
    body = b'{"text": "' + b"a" * BODY_LIMIT + b'"}'

    with api.serving(settings) as client:
        response = client.post(
            "/api/speech", content=body, headers={"content-type": "application/json"}
        )

    assert response.status_code == 413
    assert envelope(response) == {
        "code": "PAYLOAD_TOO_LARGE",
        "message": "The request is too large.",
    }
    assert api.synthesizer.calls == []


def test_a_body_that_declares_no_size_and_streams_past_the_limit_is_413_at_the_route(
    api,
):
    settings = reading(api)
    chunk = b"a" * 65536
    body = CountedBody(*([chunk] * 32), b"a")  # 2097153 bytes, no Content-Length

    with api.serving(settings) as client:
        response = client.post(
            "/api/speech", content=body, headers={"content-type": "application/json"}
        )

    assert response.status_code == 413
    assert envelope(response)["code"] == "PAYLOAD_TOO_LARGE"


# ---- The request log and the door ----


def test_the_request_log_is_one_line_and_holds_no_text(api, caplog):
    caplog.set_level(logging.INFO, logger=MIDDLEWARE_LOGGER)
    settings = reading(api)

    with api.serving(settings) as client:
        response = client.post("/api/speech", json={"text": SENTINEL})

    assert response.status_code == 200
    lines = [
        record.getMessage()
        for record in caplog.records
        if record.name == MIDDLEWARE_LOGGER
    ]
    (line,) = [line for line in lines if "/api/speech" in line]
    assert REQUEST_LOG_LINE.fullmatch(line)
    assert SENTINEL not in "\n".join(lines)


def test_the_door_asks_for_the_caller_token(api):
    settings = reading(api)

    with api.serving(settings, without_token=True) as client:
        response = client.post("/api/speech", json={"text": "the answer"})

    assert response.status_code == 401
    assert envelope(response)["code"] == "UNAUTHORIZED"
    assert api.synthesizer.calls == []


# ---- Health's tts ----


def test_health_says_the_reading_as_the_synthesizer_says_it_and_status_does_not_move(
    api,
):
    settings = reading(api, health=says("READY"))

    with api.serving(settings) as client:
        body = client.get("/api/health").json()

    assert body["tts"] == {"state": "READY"}
    assert body["status"] == "OK"


@pytest.mark.parametrize("health", ["NOT_READY", "FAILED"], ids=["not ready", "failed"])
def test_health_says_which_of_not_ready_and_failed(api, health):
    settings = reading(api, health=says(health))

    with api.serving(settings) as client:
        body = client.get("/api/health").json()

    assert body["tts"] == {"state": health}


def test_health_names_no_path_of_a_voice(api):
    settings = reading(api)
    settings = settings.model_copy(update={"tts_model": api.data_dir / "secret.onnx"})

    with api.serving(settings) as client:
        response = client.get("/api/health")

    assert "secret.onnx" not in response.text
    assert "secret" not in response.text


# ---- The policy carries the Blob URLs the page plays from ----


@pytest.mark.parametrize(
    "ask",
    [
        lambda client: client.post("/api/speech", json={"text": "the answer"}),
        lambda client: client.post(
            "/api/speech",
            content=b"not json at all",
            headers={"content-type": "text/plain"},
        ),
        lambda client: client.post("/api/speech", json={"text": "   "}),
        lambda client: client.post("/api/speech", json={"text": None}),
    ],
    ids=["a 200", "a 415", "a 422", "a 503"],
)
def test_the_audio_route_s_answers_carry_the_media_policy(api, ask):
    api.synthesizer = FakeSynthesizer(
        health=TtsHealth("READY", ()),
        audio=AN_AUDIO,
        error=TtsError("TTS_FAILED", "the words", "EMPTY"),
    )

    with api.serving() as client:
        response = ask(client)

    assert response.headers["content-security-policy"] == (
        "default-src 'self'; script-src 'self'; style-src 'self'; "
        "img-src 'self' data:; media-src 'self' blob:; connect-src 'self'; "
        "base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
    )


def test_the_page_s_carry_the_media_policy_too(api):
    api.build_the_page()

    with api.serving() as client:
        page = client.get("/")

    assert "media-src 'self' blob:" in page.headers["content-security-policy"]
    assert (
        page.headers["permissions-policy"]
        == "camera=(), microphone=(self), geolocation=()"
    )
