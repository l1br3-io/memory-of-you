"""The premises of the mcp module, proven on the installed SDK before anything is built on them: a server built with `log_level=None` leaves the root logger alone, a `ToolError` keeps its text and a crash keeps none, no tracing SDK is installed, a successful call writes no SDK record at INFO, and the package and its server load no graph library, the SDK and the package shadowing neither the other."""

import asyncio
import importlib.util
import json
import logging
import subprocess
import sys

import pytest
from mcp import Client
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

# A child interpreter's root logger starts clean, so what a server adds to it
# is seen. Built without `log_level=None`, the server configures logging.
LOGGING_CHILD = """
import json
import logging

from mcp.server import MCPServer

root = logging.getLogger()


def state():
    return {
        "handlers": [type(handler).__name__ for handler in root.handlers],
        "level": root.level,
    }


before = state()
MCPServer("quiet", log_level=None)
with_none = state()
MCPServer("default")
with_default = state()
print(json.dumps({"before": before, "none": with_none, "default": with_default}))
"""

IMPORT_CHILD = """
import json
import sys

import mcp
import memory_of_you.mcp
import memory_of_you.mcp.server

heavy = ("graphiti_core", "posthog", "openai", "numpy")
print(json.dumps({
    "heavy": sorted(name for name in sys.modules if name.split(".")[0] in heavy),
    "sdk": mcp.__file__,
    "ours": memory_of_you.mcp.__file__,
    "server_module": memory_of_you.mcp.server.__name__,
}))
"""

# The server as this module builds it, in an interpreter whose root logger
# starts clean: what it adds is seen.
BUILT_CHILD = """
import json
import logging
from pathlib import Path

from memory_of_you.mcp import build_server
from memory_of_you.mcp.settings import McpSettings

root = logging.getLogger()


def state():
    return {
        "handlers": [type(handler).__name__ for handler in root.handlers],
        "level": root.level,
    }


before = state()
server = build_server(
    McpSettings(
        data_dir=Path("."),
        MOY_MCP_SERVER_URL="http://127.0.0.1:8000",
        MOY_MCP_REQUEST_TIMEOUT_SECONDS=150.0,
    )
)
print(json.dumps({"before": before, "after": state(), "name": server.name}))
"""


def run_child(program: str):
    """What one isolated child interpreter printed as JSON; its stderr names the failure."""
    completed = subprocess.run(
        [sys.executable, "-I", "-c", program],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)


def server_whose_tool_raises(error: BaseException) -> MCPServer:
    """A server of one tool, `ask`, that raises `error` on every call."""
    server = MCPServer("premises", log_level=None)

    @server.tool(name="ask")
    def ask(question: str) -> str:
        raise error

    return server


def call(server: MCPServer, question: str = "q"):
    """The client's result of one call of `ask`, through the SDK's in-memory connection."""

    async def scenario():
        async with Client(server) as client:
            return await client.call_tool("ask", {"question": question})

    return asyncio.run(scenario())


def text_of(result) -> str:
    """What the model reads: the result's text blocks joined by a newline."""
    return "\n".join(block.text for block in result.content)


@pytest.fixture
def server_side_records(monkeypatch):
    """Every record a logger hands to logging while the test runs, with INFO and DEBUG both enabled on `mcp`; the level goes back after.

    The records are taken where they start, at `Logger.handle`, so a logger
    that does not propagate cannot hide one.
    """
    handled: list[logging.LogRecord] = []
    handle = logging.Logger.handle

    def recording(logger, record):
        handled.append(record)
        handle(logger, record)

    monkeypatch.setattr(logging.Logger, "handle", recording)
    logger = logging.getLogger("mcp")
    level_before = logger.level
    logger.setLevel(logging.DEBUG)
    yield handled
    logger.setLevel(level_before)


def test_a_server_built_with_log_level_none_adds_no_root_handler_and_changes_no_level():
    states = run_child(LOGGING_CHILD)

    assert states["before"]["handlers"] == []
    assert states["none"] == states["before"]
    # The same interpreter, built without the argument: the server configures
    # logging, so the argument is what keeps the root logger ours.
    assert len(states["default"]["handlers"]) == 1
    assert states["default"]["level"] == logging.INFO


def test_a_tool_error_reaches_the_client_as_an_error_with_its_text():
    result = call(server_whose_tool_raises(ToolError("TOKEN_UNREADABLE: the sentence")))

    assert result.is_error is True
    assert text_of(result) == "Error executing tool ask: TOKEN_UNREADABLE: the sentence"


def test_a_crash_reaches_the_client_as_the_fixed_text_and_none_of_its_own():
    result = call(server_whose_tool_raises(RuntimeError("SENTINEL-crash-text")))

    assert result.is_error is True
    assert text_of(result) == "Error executing tool ask"
    assert "SENTINEL-crash-text" not in text_of(result)


@pytest.mark.parametrize("name", ["opentelemetry.sdk", "opentelemetry.exporter"])
def test_no_tracing_sdk_and_no_exporter_is_installed(name):
    assert importlib.util.find_spec(name) is None


def test_a_successful_call_writes_no_record_at_info_or_above_from_the_server_side(
    server_side_records,
):
    server = MCPServer("premises", log_level=None)

    @server.tool(name="ask")
    def ask(question: str) -> str:
        return "answered"

    result = call(server)

    assert result.is_error is False
    loud = [
        (record.name, record.getMessage())
        for record in server_side_records
        if record.levelno >= logging.INFO
        and record.name.startswith(("mcp.server", "mcp.shared"))
    ]
    assert loud == []


def test_importing_the_package_loads_no_graph_library():
    assert run_child(IMPORT_CHILD)["heavy"] == []


def test_the_sdk_and_this_package_do_not_shadow_each_other():
    seen = run_child(IMPORT_CHILD)

    # `import mcp` is the SDK, out of site-packages; `memory_of_you.mcp` is
    # this module, and its server imports under it.
    assert seen["sdk"].endswith("site-packages/mcp/__init__.py")
    assert seen["ours"].endswith("memory_of_you/mcp/__init__.py")
    assert seen["server_module"] == "memory_of_you.mcp.server"


def test_the_server_as_built_adds_no_handler_to_the_root_logger():
    states = run_child(BUILT_CHILD)

    assert states["before"]["handlers"] == []
    assert states["after"] == states["before"]
    assert states["name"] == "memory-of-you"
