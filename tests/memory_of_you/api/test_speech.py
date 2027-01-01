"""The transcription route through the app: the one type it takes, the body cut by its own count, the container checked before the engine, the envelope on every failure, and health's speech.

The recognizer behind the app is a fake that says what the test told it, so
no model is loaded and no audio is transcribed here. Nothing of the audio or
the transcript is asserted to appear in any log: the tests that read the
records assert the absence of both.
"""

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter, sleep

import pytest

from tests.memory_of_you.api.conftest import WAV, envelope
from tests.memory_of_you.api.test_caller import CountedBody
from tests.memory_of_you.fakes.speech import (
    BlockingRecognizer,
    FakeFactory,
    FakeRecognizer,
)
from tests.memory_of_you.speech.fixtures import (
    SUBFORMAT_FLOAT,
    SUBFORMAT_PCM,
    fmt_extensible,
    wav_bytes,
)

SPEECH_LOGGER = "memory_of_you.speech.transcriber"
MIDDLEWARE_LOGGER = "memory_of_you.api.middleware"
A_WAV = wav_bytes(frames=b"\x01\x00\x02\x00")
TRANSCRIPT = "  a spoken question\n"

# A body that is not a WAV of the contract: every way to break it that the
# container's own tests showed, through the route.
NOT_A_WAV = [
    wav_bytes(frames=b"\x01\x00\x02\x00\x03\x00\x04\x00", channels=2),
    wav_bytes(frames=b"\x01\x02\x03\x04", bits_per_sample=8),
    wav_bytes(frames=A_WAV, sample_rate=44_100),
    wav_bytes(frames=A_WAV, audio_format=3),
    wav_bytes(frames=A_WAV, fmt_body=fmt_extensible(SUBFORMAT_PCM)),
    wav_bytes(frames=A_WAV, fmt_body=fmt_extensible(SUBFORMAT_FLOAT)),
    wav_bytes(frames=b"\x01\x00\x01\x00\x00"),
    wav_bytes(frames=b"\x01\x00", data_size=8),
    wav_bytes(frames=b"", data_size=0),
    wav_bytes(frames=A_WAV, data_before_fmt=True),
    wav_bytes(frames=A_WAV, with_data=False),
    wav_bytes(frames=A_WAV, fmt_size=0),
    b"",
    b"RIFF",
    b"not a wave file at all, just words",
    b"\x89PNG\r\n\x1a\n" + b"\x00" * 16,
]
NOT_A_WAV_IDS = [
    "stereo",
    "8 bits",
    "44100 a second",
    "a format of 3",
    "an extended header, PCM",
    "an extended header, float",
    "a data chunk of five bytes",
    "a data size past the end",
    "no frame in the data chunk",
    "data before fmt",
    "no data chunk",
    "a fmt chunk of no size",
    "empty bytes",
    "a bare RIFF",
    "text",
    "a PNG",
]

REQUEST_LOG_LINE = re.compile(
    r"api\.request method=POST path=/api/transcriptions status=\d{3} seconds=\d+\.\d{3}"
)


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


def speaking(api, transcript: str = TRANSCRIPT, error: Exception | None = None):
    """The app wired to a recognizer that says what the test told it, on settings whose three files are there."""
    api.recognizer = FakeFactory(FakeRecognizer(transcript=transcript, error=error))
    return named_files(api)


# ---- The ready path ----


def test_a_wav_of_the_contract_is_transcribed_and_the_text_comes_back_as_a_draft(api):
    settings = speaking(api)

    with api.serving(settings) as client:
        response = client.post("/api/transcriptions", content=A_WAV, headers=WAV)

    assert response.status_code == 200
    assert response.json() == {"text": "a spoken question"}
    assert response.headers["cache-control"] == "no-store"


def test_a_transcript_that_cleans_to_nothing_is_a_200_of_an_empty_text(api):
    settings = speaking(api, transcript="\x00 \x07 \n")

    with api.serving(settings) as client:
        response = client.post("/api/transcriptions", content=A_WAV, headers=WAV)

    assert response.status_code == 200
    assert response.json() == {"text": ""}


def dictate(client):
    """One post of the WAV, from another thread of the test."""
    return client.post("/api/transcriptions", content=A_WAV, headers=WAV)


def test_two_requests_run_one_after_the_other_and_both_are_answered(api):
    recognizer = BlockingRecognizer()
    api.recognizer = FakeFactory(recognizer)
    settings = named_files(api)

    with api.serving(settings) as client, ThreadPoolExecutor() as pool:
        first = pool.submit(dictate, client)
        assert recognizer.started.wait(10), "the first decode never began"
        second = pool.submit(dictate, client)
        # The second's decode waits on the lock: give it a moment to arrive.
        sleep(0.05)
        assert recognizer.decodes == 1
        recognizer.release.set()
        first_reply = first.result(timeout=30)
        second_reply = second.result(timeout=30)

    assert first_reply.status_code == 200
    assert second_reply.status_code == 200
    assert recognizer.timeline == ["start", "end", "start", "end"]
    assert api.recognizer.calls == 1


def test_the_page_answers_while_one_transcription_is_in_flight(api):
    recognizer = BlockingRecognizer()
    api.recognizer = FakeFactory(recognizer)
    settings = named_files(api)

    with api.serving(settings) as client, ThreadPoolExecutor() as pool:
        flight = pool.submit(dictate, client)
        assert recognizer.started.wait(10), "the decode never began"
        started = perf_counter()
        health = client.get("/api/health")
        elapsed = perf_counter() - started
        recognizer.release.set()
        reply = flight.result(timeout=30)

    assert health.status_code == 200
    assert reply.status_code == 200
    assert elapsed < 1.0  # health was answered while the decode ran


# ---- The container is checked before the engine ----


@pytest.mark.parametrize("body", NOT_A_WAV, ids=NOT_A_WAV_IDS)
def test_a_body_that_is_not_a_wav_of_the_contract_is_422_and_the_recognizer_is_never_called(
    api, body
):
    settings = speaking(api)

    with api.serving(settings) as client:
        response = client.post("/api/transcriptions", content=body, headers=WAV)

    assert response.status_code == 422
    assert envelope(response) == {
        "code": "VALIDATION_ERROR",
        "message": "The request is not valid.",
    }
    assert api.recognizer.calls == 0


# ---- The one content type ----


@pytest.mark.parametrize(
    "content_type, status",
    [
        ("text/plain", 415),
        ("application/json", 415),
        ("audio/mpeg", 415),
        ("audio/wavx", 415),
        ("audio/wave", 415),
        (None, 415),
        ("audio/wav", 200),
        ("audio/wav; charset=binary", 200),
    ],
)
def test_only_audio_wav_is_accepted_and_nothing_else_pulls_the_body(
    api, content_type, status
):
    settings = speaking(api)
    body = CountedBody(A_WAV)
    headers = {} if content_type is None else {"content-type": content_type}

    with api.serving(settings) as client:
        response = client.post("/api/transcriptions", content=body, headers=headers)

    assert response.status_code == status
    if status == 415:
        assert envelope(response) == {
            "code": "UNSUPPORTED_MEDIA_TYPE",
            "message": "Send the request as WAV audio.",
        }
        assert body.pulled == 0  # the type was refused before the body was read
    assert api.recognizer.calls == (1 if status == 200 else 0)


# ---- The route's own count ----


def test_a_body_that_declares_no_size_and_streams_past_two_mebibytes_is_413_at_the_route(
    api,
):
    settings = speaking(api)
    chunk = b"\x00" * 65536
    body = CountedBody(*([chunk] * 32), b"\x00")  # 2097153 bytes, no Content-Length

    with api.serving(settings) as client:
        response = client.post("/api/transcriptions", content=body, headers=WAV)

    assert response.status_code == 413
    assert envelope(response) == {
        "code": "PAYLOAD_TOO_LARGE",
        "message": "The request is too large.",
    }
    assert api.recognizer.calls == 0


def test_a_body_of_exactly_two_mebibytes_goes_in(api):
    settings = speaking(api, transcript="two megabytes")
    frames = b"\x00\x01" * 1048554  # the header 44: a contract WAV of exactly 2 MiB
    body = CountedBody(wav_bytes(frames=frames))  # no Content-Length

    assert sum(len(part) for part in body.chunks) == 2 * 1024 * 1024

    with api.serving(settings) as client:
        response = client.post("/api/transcriptions", content=body, headers=WAV)

    assert response.status_code == 200
    assert response.json() == {"text": "two megabytes"}


# ---- What the engine raises ----


def test_an_engine_that_raises_is_503_speech_failed_with_its_class_logged(api, caplog):
    settings = speaking(api, error=RuntimeError("<a path> <a text>"))

    with (
        caplog.at_level(logging.WARNING, logger=SPEECH_LOGGER),
        caplog.at_level(logging.INFO, logger=MIDDLEWARE_LOGGER),
        api.serving(settings) as client,
    ):
        response = client.post("/api/transcriptions", content=A_WAV, headers=WAV)

    assert response.status_code == 503
    assert envelope(response) == {
        "code": "SPEECH_FAILED",
        "message": "Speech recognition failed. The server log says why.",
    }
    warnings = [
        record.getMessage() for record in caplog.records if record.name == SPEECH_LOGGER
    ]
    assert warnings == ["speech.failed code=SPEECH_FAILED cause=RuntimeError"]
    written = "\n".join(record.getMessage() for record in caplog.records)
    assert "<a path>" not in written
    assert "<a text>" not in written
    # The route's own record is the request log's one line, and nothing more.
    (line,) = [
        record.getMessage()
        for record in caplog.records
        if record.name == MIDDLEWARE_LOGGER
    ]
    assert REQUEST_LOG_LINE.fullmatch(line)


# ---- Speech off and not ready ----


def test_speech_off_refuses_whatever_the_body_and_health_says_off(api, caplog):
    body = CountedBody(b"whatever at all")

    with (
        caplog.at_level(logging.WARNING, logger=SPEECH_LOGGER),
        api.serving() as client,
    ):
        response = client.post("/api/transcriptions", content=body, headers=WAV)
        health = client.get("/api/health").json()

    assert response.status_code == 503
    assert envelope(response) == {
        "code": "SPEECH_NOT_CONFIGURED",
        "message": "Speech recognition is not set up. The server log says what is missing.",
    }
    assert health["speech"] == {"state": "OFF", "language": None}
    (warning,) = [
        record.getMessage() for record in caplog.records if record.name == SPEECH_LOGGER
    ]
    assert (
        warning == "speech.unavailable state=OFF missing=encoder,decoder,tokens"
    )  # the parts by setting, and never a path


def test_not_ready_refuses_whatever_the_body_and_health_says_which(api, caplog):
    encoder = api.data_dir / "encoder.int8.onnx"
    encoder.write_bytes(b"")
    settings = api.settings(
        speech_encoder=encoder, speech_decoder=api.data_dir
    )  # a directory, not a file; tokens unset
    body = CountedBody(b"whatever at all")

    with (
        caplog.at_level(logging.WARNING, logger=SPEECH_LOGGER),
        api.serving(settings) as client,
    ):
        response = client.post("/api/transcriptions", content=body, headers=WAV)
        health = client.get("/api/health").json()

    assert response.status_code == 503
    assert envelope(response)["code"] == "SPEECH_NOT_CONFIGURED"
    assert health["speech"] == {"state": "NOT_READY", "language": None}
    (warning,) = [
        record.getMessage() for record in caplog.records if record.name == SPEECH_LOGGER
    ]
    assert warning == "speech.unavailable state=NOT_READY missing=decoder,tokens"
