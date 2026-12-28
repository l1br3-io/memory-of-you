"""Tests for memory_of_you.graph.cloud: the cloud completer, its state, its one call and what the request holds."""

import asyncio
import logging
import os
import socket
from dataclasses import asdict
from pathlib import Path

import pytest
from pydantic import BaseModel

from memory_of_you.graph import cloud_key
from memory_of_you.graph.cloud import (
    CloudCompleter,
    CloudHealth,
    CloudSettings,
    resolve,
    split_base_url,
)
from memory_of_you.graph.cloud_key import (
    KEY_FILE_NAME,
    KeyFileError,
    key_file,
    read_key,
)
from tests.memory_of_you.graph.test_cloud_premises import Transport

LOGGER = "memory_of_you.graph.cloud"
KEY = "MARKER-key-9c2e"
PATH_MARKER = "MARKER-path-4b7d"
HOST = "cloud.example"
BASE_URL = f"https://{HOST}/v1"
MODEL = "cloud-model"


@pytest.fixture(autouse=True)
def no_cloud_variable_from_the_shell(monkeypatch):
    for name in list(os.environ):
        if name.startswith("MOY_CLOUD_LLM_"):
            monkeypatch.delenv(name)
    # The once-per-process warnings of the key reader start over for each test.
    monkeypatch.setattr(cloud_key, "_warned_rules", set())
    monkeypatch.setattr(cloud_key, "_mode_warned", False)


class Draft(BaseModel):
    answer: str


class FakeResolve:
    """Stands in for the module's own name lookup and records what it was asked."""

    def __init__(self, addresses=frozenset({"192.0.2.9"})) -> None:
        self.addresses = addresses
        self.calls: list[tuple[str, int]] = []

    async def __call__(self, host: str, port: int) -> frozenset[str]:
        self.calls.append((host, port))
        return self.addresses


def make_key(data_dir: Path, content: str = KEY) -> Path:
    path = key_file(data_dir)
    path.write_text(content, encoding="ascii")
    path.chmod(0o600)
    return path


def completer(
    data_dir: Path, **settings
) -> tuple[CloudCompleter, Transport, FakeResolve]:
    """A completer on a transport that answers, a name lookup that answers and the real key reader."""
    transport = Transport()
    resolve_ = FakeResolve()
    built = CloudCompleter(
        CloudSettings(data_dir=data_dir, **settings),
        read_key=read_key,
        resolve=resolve_,
        transport=transport.transport,
    )
    return built, transport, resolve_


def warned(caplog) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.levelno == logging.WARNING
    ]


# ---- Ready or not ----


def test_with_neither_setting_the_state_is_off(tmp_path):
    built, _, lookup = completer(tmp_path)

    assert built.state() == CloudHealth("OFF", None, None, ())
    assert lookup.calls == []


def test_ready_when_both_settings_follow_their_rules_and_the_key_file_its(tmp_path):
    make_key(tmp_path)
    built, transport, lookup = completer(
        tmp_path, cloud_llm_base_url=BASE_URL, cloud_llm_model=MODEL
    )

    assert built.state() == CloudHealth("READY", MODEL, HOST, ())
    assert lookup.calls == []
    assert transport.requests == []


@pytest.mark.parametrize(
    ("settings", "missing"),
    [
        ({"cloud_llm_model": MODEL}, ("base_url", "key")),
        ({"cloud_llm_base_url": BASE_URL}, ("model", "key")),
        ({"cloud_llm_base_url": BASE_URL, "cloud_llm_model": ""}, ("model", "key")),
        ({"cloud_llm_base_url": BASE_URL, "cloud_llm_model": "  "}, ("model", "key")),
    ],
    ids=["a model alone", "an address alone", "an empty model", "a blank model"],
)
def test_otherwise_not_ready_with_missing_naming_what_is_wrong_each_once_in_order(
    tmp_path, settings, missing
):
    built, _, _ = completer(tmp_path, **settings)

    # A blank model is no model: the health carries its name only when it is set.
    # The host is carried whenever the address follows its rule, ready or not.
    named = (settings.get("cloud_llm_model") or "").strip() or None
    host = HOST if "cloud_llm_base_url" in settings else None
    assert built.state() == CloudHealth("NOT_READY", named, host, missing)


def test_without_the_key_file_missing_names_the_key_alone(tmp_path):
    built, _, _ = completer(
        tmp_path, cloud_llm_base_url=BASE_URL, cloud_llm_model=MODEL
    )

    assert built.state() == CloudHealth("NOT_READY", MODEL, HOST, ("key",))


def test_a_key_file_that_breaks_a_rule_is_not_ready_naming_the_key(tmp_path):
    make_key(tmp_path, f"{KEY} with a space")
    built, _, _ = completer(
        tmp_path, cloud_llm_base_url=BASE_URL, cloud_llm_model=MODEL
    )

    assert built.state() == CloudHealth("NOT_READY", MODEL, HOST, ("key",))


# ---- The first test of the area: the base URL's rule ----


@pytest.mark.parametrize(
    "url",
    [
        "http://cloud.example/v1",
        "https://user:secret@cloud.example/v1",
        "https://cloud.example/v1?api-key=secret",
        "https://cloud.example/v1#frag",
        "ftp://cloud.example/v1",
        "https://cloud.example:port/v1",
        "https://cloud_example.com/v1",
        "cloud.example/v1",
        "https:///v1",
        "https://cloud.example/v1//x",
        "https://cloud.example/v1 with a space",
    ],
    ids=[
        "http off loopback",
        "user information",
        "a query",
        "a fragment",
        "another scheme",
        "a port that is not one",
        "an underscore in the host",
        "no scheme",
        "no host",
        "an empty path segment",
        "a space in the path",
    ],
)
def test_a_base_url_that_breaks_its_rule_is_not_ready_naming_base_url(tmp_path, url):
    make_key(tmp_path)
    built, _, lookup = completer(
        tmp_path, cloud_llm_base_url=url, cloud_llm_model=MODEL
    )

    assert built.state() == CloudHealth("NOT_READY", MODEL, None, ("base_url",))
    assert lookup.calls == []
    with pytest.raises(ValueError):
        split_base_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8080/v1",
        "http://localhost:11434/v1",
        "http://[::1]:8080/v1",
        "http://127.9.9.9/v1",
    ],
)
def test_plain_http_on_loopback_is_within_the_rule(tmp_path, url):
    make_key(tmp_path)
    built, _, _ = completer(tmp_path, cloud_llm_base_url=url, cloud_llm_model=MODEL)

    assert built.state().state == "READY"


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (
            "https://cloud.example/v1",
            ("cloud.example", 443, "https://cloud.example/v1"),
        ),
        (
            "https://cloud.example/v1/",
            ("cloud.example", 443, "https://cloud.example/v1"),
        ),
        (
            "https://Cloud.Example:8443/v1",
            ("cloud.example", 8443, "https://cloud.example:8443/v1"),
        ),
        ("https://cloud.example", ("cloud.example", 443, "https://cloud.example")),
        ("https://cloud.example/", ("cloud.example", 443, "https://cloud.example")),
        ("http://127.0.0.1:8080", ("127.0.0.1", 8080, "http://127.0.0.1:8080")),
        ("http://[::1]:8080/v1", ("::1", 8080, "http://[::1]:8080/v1")),
        ("http://[::1]/v1", ("::1", 80, "http://[::1]/v1")),
    ],
)
def test_split_base_url_gives_the_host_the_port_and_the_base(url, expected):
    assert split_base_url(url) == expected


# ---- Never raises, resolves no name, sends nothing ----


def test_state_never_raises_and_resolves_no_name_and_sends_nothing(
    tmp_path, monkeypatch
):
    def no_lookup(*args, **kwargs):
        raise AssertionError("state() resolved a name")

    monkeypatch.setattr(socket, "getaddrinfo", no_lookup)
    make_key(tmp_path)
    for settings in [
        {},
        {"cloud_llm_base_url": BASE_URL},
        {"cloud_llm_base_url": BASE_URL, "cloud_llm_model": MODEL},
        {"cloud_llm_base_url": "http://[not-an-address/v1", "cloud_llm_model": MODEL},
    ]:
        built, transport, lookup = completer(tmp_path, **settings)
        for _ in range(2):
            assert built.state().state in {"OFF", "NOT_READY", "READY"}
        assert lookup.calls == []
        assert transport.requests == []


def test_an_unexpected_failure_in_state_is_not_ready_and_never_raises(tmp_path, caplog):
    def exploding(data_dir):
        raise RuntimeError("a failure no rule foresaw")

    make_key(tmp_path)
    built = CloudCompleter(
        CloudSettings(
            data_dir=tmp_path, cloud_llm_base_url=BASE_URL, cloud_llm_model=MODEL
        ),
        read_key=exploding,
        resolve=FakeResolve(),
        transport=Transport().transport,
    )
    with caplog.at_level(logging.WARNING):
        health = built.state()

    assert health == CloudHealth("NOT_READY", MODEL, HOST, ("key",))
    warnings = "".join(warned(caplog))
    assert "RuntimeError" in warnings
    assert KEY not in warnings


def test_health_carries_the_host_and_never_the_path_or_the_key(tmp_path):
    make_key(tmp_path)
    built, _, _ = completer(
        tmp_path,
        cloud_llm_base_url=f"https://{HOST}/{PATH_MARKER}",
        cloud_llm_model=MODEL,
    )

    health = built.state()

    assert health.host == HOST
    assert health.model == MODEL
    assert KEY not in repr(asdict(health))
    assert PATH_MARKER not in repr(asdict(health))
    assert not hasattr(health, "key")


def test_a_key_file_others_can_read_is_warned_of_once_through_the_state(
    tmp_path, caplog
):
    make_key(tmp_path).chmod(0o640)
    built, _, _ = completer(
        tmp_path, cloud_llm_base_url=BASE_URL, cloud_llm_model=MODEL
    )
    with caplog.at_level(logging.WARNING):
        for _ in range(3):
            assert built.state().state == "READY"

    assert warned(caplog) == [f"cloud.key_file={KEY_FILE_NAME} mode=0640"]


def test_with_the_key_file_absent_nothing_is_made_and_no_directory_written(tmp_path):
    data_dir = tmp_path / "data"
    built, _, _ = completer(
        data_dir, cloud_llm_base_url=BASE_URL, cloud_llm_model=MODEL
    )

    assert built.state() == CloudHealth("NOT_READY", MODEL, HOST, ("key",))
    assert not data_dir.exists()

    data_dir.mkdir()
    built, _, _ = completer(
        data_dir, cloud_llm_base_url=BASE_URL, cloud_llm_model=MODEL
    )
    assert built.state().missing == ("key",)
    assert list(data_dir.iterdir()) == []
    with pytest.raises(KeyFileError):
        read_key(data_dir)


def test_the_settings_read_the_two_variables(tmp_path, monkeypatch):
    assert CloudSettings(data_dir=tmp_path).cloud_llm_output == "json_schema"
    monkeypatch.setenv("MOY_CLOUD_LLM_BASE_URL", BASE_URL)
    monkeypatch.setenv("MOY_CLOUD_LLM_MODEL", MODEL)
    monkeypatch.setenv("MOY_CLOUD_LLM_OUTPUT", "json_object")

    settings = CloudSettings(data_dir=tmp_path)

    assert settings.cloud_llm_base_url == BASE_URL
    assert settings.cloud_llm_model == MODEL
    assert settings.cloud_llm_output == "json_object"
    with pytest.raises(ValueError):
        CloudSettings(data_dir=tmp_path, cloud_llm_output="yaml")


# ---- The module's own name lookup ----


def test_resolve_asks_the_system_for_the_addresses_of_the_host_and_its_port(
    monkeypatch,
):
    asked = []

    def getaddrinfo(host, port, family, type_):
        asked.append((host, port, family, type_))
        return [
            (
                socket.AF_INET6,
                socket.SOCK_STREAM,
                6,
                "",
                ("2606:4700::6810:85e5", 443, 0, 0),
            ),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.9", 443)),
        ]

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)

    assert asyncio.run(resolve(HOST, 443)) == frozenset(
        {"2606:4700::6810:85e5", "192.0.2.9"}
    )
    assert asked == [(HOST, 443, 0, socket.SOCK_STREAM)]


def test_resolve_raises_the_system_error_when_the_name_does_not_resolve(monkeypatch):
    def nowhere(*args):
        raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")

    monkeypatch.setattr(socket, "getaddrinfo", nowhere)

    with pytest.raises(OSError):
        asyncio.run(resolve("nowhere.example", 443))
