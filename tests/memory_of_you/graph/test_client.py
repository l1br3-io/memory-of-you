"""Tests for memory_of_you.graph.settings and memory_of_you.graph.client: the graph settings, and the one construction that binds every Graphiti client to Ollama."""

import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from pydantic import ValidationError

from memory_of_you.graph.settings import GraphSettings
from memory_of_you.settings import AppSettings

ROOT = Path(__file__).resolve().parents[3]
TEN_FIELDS = {
    "graph_path",
    "llm_model",
    "embedding_model",
    "embedding_dim",
    "structured_output_mode",
    "llm_timeout_seconds",
    "llm_max_retries",
    "group_id",
    "fact_limit",
    "episode_limit",
}

# Nothing listens on this loopback port, so a client that were contacted would
# fail: every client built here is only read, never used.
OLLAMA_URL = "http://127.0.0.1:1"
BASE_URL = f"{OLLAMA_URL}/v1"

# The Graphiti object is built in a child interpreter: the construction sets a
# process-wide variable, an audit hook cannot be removed, and Graphiti's import
# is heavy enough to keep out of this process. Graphiti switches its telemetry
# off under pytest, so the child hides pytest to run the branch the shell
# variable controls; nothing here is ever sent.
CHILD = """
import dataclasses
import json
import os
import sys

sys.modules.pop("pytest", None)

import openai
from graphiti_core.cross_encoder.client import CrossEncoderClient
from graphiti_core.driver.driver import GraphDriver
from graphiti_core.embedder.client import EmbedderClient
from graphiti_core.llm_client.client import LLMClient
from graphiti_core.telemetry.telemetry import is_telemetry_enabled

from memory_of_you.graph.client import build_graph
from memory_of_you.graph.settings import GraphSettings

# The audit events a connection or a name lookup raises; the names are rows of
# the audit events table in the Python docs.
NETWORK_EVENTS = {
    "socket.connect",
    "socket.sendto",
    "socket.sendmsg",
    "socket.getaddrinfo",
    "socket.gethostbyname",
    "socket.gethostbyaddr",
    "socket.getnameinfo",
}
network_events = []
sys.addaudithook(
    lambda event, args: network_events.append(event) if event in NETWORK_EVENTS else None
)


class RecordingDriver:
    # Answers every method call by recording its name, so a construction that
    # touched the database would leave a trace.
    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        def method(*args, **kwargs):
            self.calls.append(name)

        return method


GraphDriver.register(RecordingDriver)  # Graphiti refuses a driver of another type


def children(obj):
    if isinstance(obj, dict):
        return list(obj.values())
    if isinstance(obj, (list, tuple, set, frozenset)):
        return list(obj)
    attributes = getattr(obj, "__dict__", None)
    if attributes is not None:
        return list(attributes.values())
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return [getattr(obj, field.name) for field in dataclasses.fields(obj)]
    return []


def instances(root, kind):
    # Every object of the kind reachable from the root through the instances of
    # Graphiti and openai; the internals of other libraries are not walked.
    found, seen, pending = [], set(), [root]
    while pending:
        obj = pending.pop()
        if id(obj) in seen:
            continue
        seen.add(id(obj))
        if isinstance(obj, kind):
            found.append(obj)
        if type(obj).__module__.startswith(("graphiti_core", "openai")):
            pending.extend(children(obj))
    return found


settings = GraphSettings(
    data_dir=sys.argv[1],
    ollama_url="__OLLAMA_URL__",
    llm_model="custom:2b",
    embedding_model="custom-embed",
    embedding_dim=512,
    structured_output_mode="json_object",
    llm_timeout_seconds=12.5,
    llm_max_retries=3,
)
driver = RecordingDriver()
results = {
    "pytest_imported": "pytest" in sys.modules,
    "telemetry_before": is_telemetry_enabled(),
}

graphiti = build_graph(settings, driver)

PHASES = ("connect", "read", "write", "pool")


def seconds_of(client):
    # openai keeps whatever it was given: a number, or one with the four phases.
    timeout = client.timeout
    if isinstance(timeout, (int, float)):
        return {phase: float(timeout) for phase in PHASES}
    return {phase: float(getattr(timeout, phase)) for phase in PHASES}


http_clients = instances(graphiti, openai.AsyncOpenAI)
results["http_clients"] = [
    {
        "base_url": str(client.base_url),
        "timeout": seconds_of(client),
        "max_retries": client.max_retries,
    }
    for client in http_clients
]
results["llm_clients"] = sorted(type(c).__name__ for c in instances(graphiti, LLMClient))
results["embedders"] = sorted(type(c).__name__ for c in instances(graphiti, EmbedderClient))
results["rerankers"] = sorted(
    type(c).__name__ for c in instances(graphiti, CrossEncoderClient)
)
results["llm"] = {
    "model": graphiti.llm_client.model,
    "runtime_model": graphiti.llm_runtime.model.id,
    "output_mode": getattr(graphiti.llm_client, "structured_output_mode", None),
}
results["embedding"] = {
    "model": graphiti.embedder.config.embedding_model,
    "dimension": graphiti.embedder.config.embedding_dim,
}
results["max_coroutines"] = graphiti.max_coroutines
results["telemetry_after"] = is_telemetry_enabled()
results["variable"] = os.environ["GRAPHITI_TELEMETRY_ENABLED"]
results["pytest_imported_after"] = "pytest" in sys.modules
results["network_events"] = network_events
results["driver_calls"] = driver.calls
print(json.dumps(results))
"""


@pytest.fixture(autouse=True)
def no_graph_variables(monkeypatch):
    """Remove every variable the graph settings read, so a default is the spec's."""
    for field in TEN_FIELDS:
        monkeypatch.delenv(f"MOY_{field.upper()}", raising=False)


@pytest.fixture(scope="module")
def data_dir(tmp_path_factory):
    return tmp_path_factory.mktemp("graph")


@pytest.fixture(scope="module")
def built(data_dir):
    """What one child interpreter saw while building the graph with non-default settings."""
    completed = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            CHILD.replace("__OLLAMA_URL__", OLLAMA_URL),
            str(data_dir),
        ],
        capture_output=True,
        text=True,
        check=False,
        env={
            **os.environ,
            "GRAPHITI_TELEMETRY_ENABLED": "true",
            # The cloud client's own variables, set to prove they redirect nothing.
            "OPENAI_API_KEY": "sk-not-a-real-key",
            "OPENAI_BASE_URL": "https://api.openai.com/v1",
        },
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)


def test_graph_settings_carries_the_ten_fields_of_the_spec():
    assert set(GraphSettings.model_fields) - set(AppSettings.model_fields) == TEN_FIELDS


def test_every_field_defaults_to_the_specs_value(tmp_path):
    settings = GraphSettings(data_dir=tmp_path)

    assert settings.graph_path is None
    assert settings.llm_model == "deepseek-r1:7b"
    assert settings.embedding_model == "nomic-embed-text"
    assert settings.embedding_dim == 768
    assert settings.structured_output_mode == "json_schema"
    assert settings.llm_timeout_seconds == 600.0
    assert settings.llm_max_retries == 0
    assert settings.group_id == "telegram"
    assert settings.fact_limit == 10
    assert settings.episode_limit == 20


def test_without_a_graph_path_the_graph_lives_in_the_data_directory(tmp_path):
    settings = GraphSettings(data_dir=tmp_path)

    assert settings.graph_file == tmp_path / "graph.rl"


def test_a_configured_graph_path_wins_over_the_data_directory(tmp_path):
    chosen = tmp_path / "chosen.rl"

    assert GraphSettings(data_dir=tmp_path, graph_path=chosen).graph_file == chosen


def test_a_graph_path_from_the_environment_is_read(monkeypatch, tmp_path):
    monkeypatch.setenv("MOY_GRAPH_PATH", str(tmp_path / "from-env.rl"))

    assert GraphSettings(data_dir=tmp_path).graph_file == tmp_path / "from-env.rl"


def test_an_output_mode_outside_the_two_is_refused(tmp_path):
    with pytest.raises(ValidationError, match="structured_output_mode"):
        GraphSettings(data_dir=tmp_path, structured_output_mode="yaml")


def test_one_http_client_serves_every_graphiti_client_at_the_ollama_address(built):
    assert [client["base_url"].rstrip("/") for client in built["http_clients"]] == [
        BASE_URL
    ]


def test_the_llm_is_the_generic_client_and_none_is_the_cloud_client(built):
    assert built["llm_clients"] == ["OpenAIGenericClient"]
    assert built["embedders"] == ["OpenAIEmbedder"]
    assert built["rerankers"] == ["OpenAIRerankerClient"]


def test_model_dimension_and_output_mode_match_the_settings(built):
    assert built["llm"] == {
        "model": "custom:2b",
        "runtime_model": "custom:2b",
        "output_mode": "json_object",
    }
    assert built["embedding"] == {"model": "custom-embed", "dimension": 512}


def test_timeout_and_retries_reach_the_http_client(built):
    # Neither value is the library's own: openai keeps a client for ten minutes
    # with a five second connect, and retries twice.
    (client,) = built["http_clients"]

    assert client["timeout"] == {
        "connect": 12.5,
        "read": 12.5,
        "write": 12.5,
        "pool": 12.5,
    }
    assert client["max_retries"] == 3


def test_telemetry_is_switched_off_before_the_graph_is_built(built):
    # Read on the live branch: pytest is out of sys.modules and the shell said true.
    assert built["pytest_imported"] is False
    assert built["pytest_imported_after"] is False
    assert built["telemetry_before"] is True

    assert built["variable"] == "false"
    assert built["telemetry_after"] is False


def test_construction_opens_no_connection_and_calls_no_driver_method(built):
    assert built["network_events"] == []
    assert built["driver_calls"] == []


def test_construction_writes_nothing_to_the_data_directory(built, data_dir):
    assert list(data_dir.iterdir()) == []


def test_the_graph_admits_one_operation_at_each_gather_site(built):
    # Graphiti's own default is twenty; the spec asks before any concurrency above one.
    assert built["max_coroutines"] == 1


# ---- How it is declared ----


def test_openai_is_declared_since_the_client_module_imports_it_by_name():
    # Until 2026-12-28 the package was installed only because graphiti-core names it.
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    names = {
        dep.split("[")[0].split(">")[0].split("<")[0] for dep in project["dependencies"]
    }

    assert "openai" in names
