"""Tests for memory_of_you.api.app: the app factory, its lifespan, and a health check that reports each dependency."""

import logging
import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient
from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route

from memory_of_you import __version__
from memory_of_you.api.app import app, create_app
from memory_of_you.api.settings import ANY_ADDRESS, SERVE_HOSTS, ApiSettings
from memory_of_you.graph import cloud_key
from memory_of_you.graph.cloud import CloudHealth
from tests.memory_of_you.api.conftest import BASE_URL, FakeOllama, no_engine
from tests.memory_of_you.fakes.cloud import (
    HOST,
    KEY,
    MODEL,
    FakeCompleter,
    make_key,
)
from tests.memory_of_you.fakes.tts import FakeSynthesizer

BOTH_MODELS = ["deepseek-r1:7b", "nomic-embed-text"]
APP_LOGGER = "memory_of_you.api.app"
# What health says of a server with no cloud setting.
CLOUD_OFF = {"state": "OFF", "model": None, "host": None, "missing": []}
# What health says of speech on a server with no model setting.
SPEECH_OFF = {"state": "OFF", "language": None}
# What health says of the reading on a server with no voice setting.
TTS_OFF = {"state": "OFF"}


def test_health_is_ok_when_ollama_answers_and_the_graph_is_open(api):
    with api.serving() as client:
        response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "OK",
        "version": __version__,
        "ollama": {"state": "REACHABLE", "missingModels": []},
        "graph": {"state": "READY", "storageForm": "file"},
        "cloud": CLOUD_OFF,
        "speech": SPEECH_OFF,
        "tts": TTS_OFF,
    }


def test_health_asks_ollama_for_the_two_models_the_graph_needs(api):
    with api.serving() as client:
        client.get("/api/health")

    assert api.ollama.check.asked == [("deepseek-r1:7b", "nomic-embed-text")]


def test_health_asks_ollama_for_the_answer_model_too_when_one_is_set(api):
    settings = api.settings(answer_model="qwen3:4b")

    with api.serving(settings) as client:
        response = client.get("/api/health")

    assert api.ollama.check.asked == [
        ("deepseek-r1:7b", "nomic-embed-text", "qwen3:4b")
    ]
    assert response.json()["ollama"] == {
        "state": "MISSING_MODELS",
        "missingModels": ["qwen3:4b"],
    }


def test_health_is_degraded_and_names_every_model_when_ollama_does_not_answer(
    api,
):
    api.ollama = FakeOllama(up=False)

    with api.serving() as client:
        response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "DEGRADED",
        "version": __version__,
        "ollama": {"state": "UNREACHABLE", "missingModels": BOTH_MODELS},
        "graph": {"state": "READY", "storageForm": "file"},
        "cloud": CLOUD_OFF,
        "speech": SPEECH_OFF,
        "tts": TTS_OFF,
    }


def test_health_is_degraded_and_names_a_model_that_is_missing(api):
    api.ollama = FakeOllama(installed=["nomic-embed-text"])

    with api.serving() as client:
        response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json()["status"] == "DEGRADED"
    assert response.json()["ollama"] == {
        "state": "MISSING_MODELS",
        "missingModels": ["deepseek-r1:7b"],
    }


def test_health_is_degraded_when_the_graph_failed_to_open_and_the_server_starts(
    api,
):
    api.opener.failing = True

    with api.serving() as client:
        response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "DEGRADED",
        "version": __version__,
        "ollama": {"state": "REACHABLE", "missingModels": []},
        "graph": {"state": "UNAVAILABLE", "storageForm": None},
        "cloud": CLOUD_OFF,
        "speech": SPEECH_OFF,
        "tts": TTS_OFF,
    }


def test_health_is_degraded_when_the_open_graph_stopped_answering(api):
    api.opener.graph.is_open = False

    with api.serving() as client:
        response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json()["status"] == "DEGRADED"
    assert response.json()["graph"] == {"state": "UNAVAILABLE", "storageForm": "file"}


def test_health_returns_no_filesystem_path(api):
    settings = api.settings(graph_path=api.data_dir / "secret-graph.rl")

    with api.serving(settings) as client:
        response = client.get("/api/health")

    body = response.text
    assert str(api.data_dir) not in body
    assert "secret-graph" not in body
    assert "/" not in body


def test_health_answers_within_its_timeout_while_the_ollama_check_hangs(api):
    api.ollama = FakeOllama(delay=0.3)

    with api.serving(api.settings(health_timeout_seconds=0.05)) as client:
        started = time.perf_counter()
        response = client.get("/api/health")
        elapsed = time.perf_counter() - started

    assert response.status_code == 200
    assert response.json()["ollama"] == {
        "state": "UNREACHABLE",
        "missingModels": BOTH_MODELS,
    }
    assert elapsed < 0.3


# ---- Lifespan ----


def test_the_lifespan_prepares_the_process_readies_the_data_dir_and_the_token_then_opens_the_graph(
    api,
):
    settings = api.settings()

    with api.serving(settings) as client:
        client.get("/api/health")
        assert api.events == ["prepare", "data_dir", "token", "open"]

    assert api.events == ["prepare", "data_dir", "token", "open", "close"]
    assert api.prepared == [settings]


def test_the_lifespan_shuts_down_cleanly_when_the_graph_failed_to_open(api):
    api.opener.failing = True

    with api.serving() as client:
        client.get("/api/health")

    assert api.events == ["prepare", "data_dir", "token"]


# ---- Settings ----


def test_the_api_settings_default_to_the_contract():
    settings = ApiSettings()

    assert settings.web_dist == Path("web/dist")
    assert settings.health_timeout_seconds == 2.0
    assert settings.allowed_hosts == ("127.0.0.1", "localhost", "::1")
    assert settings.max_body_bytes == 64 * 1024
    assert settings.serve_host == "127.0.0.1"
    assert settings.speech_encoder is None
    assert settings.speech_decoder is None
    assert settings.speech_tokens is None
    assert settings.speech_language == ""
    assert settings.speech_threads == 4
    assert settings.speech_max_bytes == 2 * 1024 * 1024
    assert settings.tts_model is None
    assert settings.tts_tokens is None
    assert settings.tts_lexicon is None
    assert settings.tts_rule_fsts is None
    assert settings.tts_speaker == 0
    assert settings.tts_threads == 4
    assert settings.tts_max_chars == 1000
    assert settings.tts_timeout_seconds == 60.0


def test_the_speech_settings_come_from_their_environment_variables(monkeypatch):
    monkeypatch.setenv("MOY_SPEECH_ENCODER", "/models/encoder.int8.onnx")
    monkeypatch.setenv("MOY_SPEECH_DECODER", "/models/decoder.int8.onnx")
    monkeypatch.setenv("MOY_SPEECH_TOKENS", "/models/tokens.txt")
    monkeypatch.setenv("MOY_SPEECH_LANGUAGE", "de")
    monkeypatch.setenv("MOY_SPEECH_THREADS", "2")
    monkeypatch.setenv("MOY_SPEECH_MAX_BYTES", "1048576")

    settings = ApiSettings()

    assert settings.speech_encoder == Path("/models/encoder.int8.onnx")
    assert settings.speech_decoder == Path("/models/decoder.int8.onnx")
    assert settings.speech_tokens == Path("/models/tokens.txt")
    assert settings.speech_language == "de"
    assert settings.speech_threads == 2
    assert settings.speech_max_bytes == 1_048_576


@pytest.mark.parametrize(
    "variable, field",
    [
        ("MOY_SPEECH_THREADS", "speech_threads"),
        ("MOY_SPEECH_MAX_BYTES", "speech_max_bytes"),
    ],
    ids=["threads", "max bytes"],
)
def test_a_speech_setting_that_cannot_work_fails_naming_its_field(
    monkeypatch, variable, field
):
    monkeypatch.setenv(variable, "0")

    # Zero threads is no computation and a limit of zero would refuse every
    # body; both would start as if nothing were wrong.
    with pytest.raises(ValidationError, match=field):
        ApiSettings()


def test_allowed_hosts_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("MOY_ALLOWED_HOSTS", '["localhost"]')

    assert ApiSettings().allowed_hosts == ("localhost",)


def test_the_body_limit_comes_from_the_environment(monkeypatch):
    monkeypatch.setenv("MOY_MAX_BODY_BYTES", "1024")

    assert ApiSettings().max_body_bytes == 1024


@pytest.mark.parametrize("value", ["0", "-1"], ids=["zero", "below zero"])
def test_a_body_limit_that_cannot_work_fails_naming_the_field(monkeypatch, value):
    monkeypatch.setenv("MOY_MAX_BODY_BYTES", value)

    # Zero would refuse every body and start as if nothing were wrong; below
    # zero is not a size at all, and the app would fall over as it is built.
    with pytest.raises(ValidationError, match="max_body_bytes"):
        ApiSettings()


# ---- The serve host ----


def test_the_serve_hosts_are_the_wildcard_and_the_three_loopback_names():
    assert ANY_ADDRESS == "0.0.0.0"
    assert SERVE_HOSTS == ("127.0.0.1", "localhost", "::1", ANY_ADDRESS)


def test_the_serve_host_is_the_loopback_address_by_default_and_no_address_bind(
    monkeypatch,
):
    settings = ApiSettings()

    assert settings.serve_host == "127.0.0.1"
    assert settings.any_address is False


def test_the_wildcard_read_from_the_environment_makes_the_bind_one_of_any_address(
    monkeypatch,
):
    monkeypatch.setenv("MOY_SERVE_HOST", "0.0.0.0")

    settings = ApiSettings()

    assert settings.serve_host == "0.0.0.0"
    assert settings.any_address is True


@pytest.mark.parametrize(
    "host", ["localhost", "::1"], ids=["a name", "an IPv6 address"]
)
def test_a_loopback_name_read_from_the_environment_is_taken_as_read_and_is_no_wildcard(
    monkeypatch, host
):
    monkeypatch.setenv("MOY_SERVE_HOST", host)

    settings = ApiSettings()

    assert settings.serve_host == host
    assert settings.any_address is False


@pytest.mark.parametrize(
    "value",
    ["192.168.1.20", "::", "LOCALHOST", "0.0.0.0 ", ""],
    ids=[
        "an address of a network",
        "the IPv6 wildcard",
        "a listed name in upper case",
        "the wildcard with a space after it",
        "the empty string",
    ],
)
def test_a_serve_host_that_is_not_one_of_the_four_fails_naming_the_field(
    monkeypatch, value
):
    monkeypatch.setenv("MOY_SERVE_HOST", value)

    # One address would leave the machine's own `just open` with nothing to
    # ask; `::` is not reasoned about; and nothing is normalised, so neither
    # a case nor a space turns something else into a listed host.
    with pytest.raises(ValidationError, match="serve_host"):
        ApiSettings()


# ---- What just serve imports ----


def test_just_serve_imports_an_app_built_by_the_factory():
    assert isinstance(app, FastAPI)
    assert create_app() is not app
    # An included router is one entry in `app.routes` in FastAPI 0.168, so the
    # paths are read through its own iterator.
    paths = [context.path for context in iter_route_contexts(app.routes)]
    assert paths == [
        "/api/health",
        "/api/answers",
        "/api/tickets",
        "/api/token",
        "/api/transcriptions",
        "/api/speech",
    ]


# ---- The assumption under the host check's tests ----


def test_the_test_client_sends_the_local_host_for_the_local_base_url():
    def host(request):
        return JSONResponse({"host": request.headers["host"]})

    echo = Starlette(routes=[Route("/", host)])

    with TestClient(echo, base_url=BASE_URL) as client:
        assert client.get("/").json() == {"host": "127.0.0.1"}


# ---- The cloud ----

PATH_MARKER = "MARKER-path-9a6d"
USER_MARKER = "MARKER-user-2e7f"
READY_IN_THE_SHELL = {
    "MOY_CLOUD_LLM_BASE_URL": f"https://{HOST}/{PATH_MARKER}/v1",
    "MOY_CLOUD_LLM_MODEL": MODEL,
}


def app_lines(caplog) -> list[str]:
    """What the app's own logger said, in order."""
    return [
        record.getMessage() for record in caplog.records if record.name == APP_LOGGER
    ]


def test_health_carries_the_clouds_state_and_never_changes_status(api):
    api.cloud = FakeCompleter(
        health=CloudHealth("NOT_READY", MODEL, HOST, ("base_url", "key"))
    )

    with api.serving() as client:
        response = client.get("/api/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "OK"
    assert body["cloud"] == {
        "state": "NOT_READY",
        "model": MODEL,
        "host": HOST,
        "missing": ["base_url", "key"],
    }


@pytest.mark.parametrize(
    "shell", [{}, READY_IN_THE_SHELL], ids=["the cloud is off", "the cloud is ready"]
)
def test_health_tells_no_secret(api, monkeypatch, shell):
    for name, value in shell.items():
        monkeypatch.setenv(name, value)
    make_key(api.data_dir)

    with api.serving() as client:
        response = client.get("/api/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "OK"
    assert KEY not in response.text
    assert PATH_MARKER not in response.text
    assert body["cloud"] == (
        CLOUD_OFF
        if not shell
        else {"state": "READY", "model": MODEL, "host": HOST, "missing": []}
    )


# ---- Speech ----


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


def test_health_says_speech_is_ready_when_the_three_files_are_there_and_status_does_not_move(
    api,
):
    settings = named_files(api)

    with api.serving(settings) as client:
        response = client.get("/api/health")

    body = response.json()
    assert body["speech"] == {"state": "READY", "language": None}
    assert body["status"] == "OK"  # READY says files, not a load
    assert "models" not in response.text  # and no path is named


def test_health_says_which_language_a_setting_fixes(api):
    settings = named_files(api)
    settings = settings.model_copy(update={"speech_language": "de"})

    with api.serving(settings) as client:
        response = client.get("/api/health")

    assert response.json()["speech"] == {"state": "READY", "language": "de"}


def test_with_no_completer_given_the_app_builds_one_that_is_off_and_reads_no_key(
    api, monkeypatch, caplog
):
    caplog.set_level(logging.WARNING)
    monkeypatch.setattr(cloud_key, "_warned_rules", set())
    app = create_app(
        api.settings(),
        open_graph=api.opener,
        engine=no_engine,
        check_ollama=api.ollama.check,
    )

    with api.serving(app=app) as client:
        response = client.get("/api/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "OK"
    assert body["cloud"] == CLOUD_OFF
    # No key file is there: a read would be warned of once, and none was.
    assert "cloud.key_file" not in caplog.text


def test_start_up_warns_once_when_the_cloud_is_not_ready_naming_what_is_missing_and_no_value(
    api, monkeypatch, caplog
):
    caplog.set_level(logging.WARNING)
    # A base URL that breaks its rule, holding a sentinel in its user part and
    # one in its path; the model is set; there is no key file.
    monkeypatch.setenv(
        "MOY_CLOUD_LLM_BASE_URL", f"https://{USER_MARKER}@{HOST}/{PATH_MARKER}/v1"
    )
    monkeypatch.setenv("MOY_CLOUD_LLM_MODEL", MODEL)

    with api.serving():
        pass
    with api.serving():  # a second start-up in the same process
        pass

    cloud_lines = [line for line in app_lines(caplog) if "cloud" in line]
    assert cloud_lines == ["api.startup cloud=NOT_READY missing=base_url,key"]
    assert USER_MARKER not in caplog.text
    assert PATH_MARKER not in caplog.text
    assert MODEL not in "\n".join(cloud_lines)


def test_start_up_says_nothing_of_a_cloud_that_is_ready_or_off(api, caplog):
    caplog.set_level(logging.WARNING)

    with api.serving():
        pass

    assert [line for line in app_lines(caplog) if "cloud" in line] == []


# ---- The synthesizer at the end ----


def test_when_the_app_stops_the_synthesizer_is_closed_with_the_graph_open(api):
    api.synthesizer = FakeSynthesizer()

    with api.serving() as client:
        client.get("/api/health")

    assert api.synthesizer.closes == 1
    assert api.events == ["prepare", "data_dir", "token", "open", "close"]


def test_when_the_graph_failed_the_synthesizer_is_still_closed(api):
    api.opener.failing = True
    api.synthesizer = FakeSynthesizer()

    with api.serving() as client:
        client.get("/api/health")

    assert api.synthesizer.closes == 1
    assert api.events == ["prepare", "data_dir", "token"]
