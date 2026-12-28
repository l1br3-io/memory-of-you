"""The command line of `moy-mcp`: no arguments, the settings read once, the process readied, the server built and run on stdio. Nothing is printed; a command that cannot begin says why in one line on stderr and starts nothing."""

import sys
from collections.abc import Sequence

from mcp.server import MCPServer
from pydantic import ValidationError

from memory_of_you.guard import prepare_process
from memory_of_you.mcp.server import build_server
from memory_of_you.mcp.settings import McpSettings

SERVED = 0
COULD_NOT_START = 2
TAKES_NO_ARGUMENTS = "moy-mcp takes no arguments."


def main(argv: Sequence[str] | None = None) -> int:
    """Run the server from the command line and return its exit code: 0 when it served until the host closed stdin, 2 when it could not begin."""
    given = sys.argv[1:] if argv is None else argv
    if given:
        return _refuse(TAKES_NO_ARGUMENTS)
    try:
        settings = McpSettings()
    except ValidationError as error:
        return _refuse(_sentence_of(error))
    prepare_process(settings)
    _serve(build_server(settings))
    return SERVED


def _serve(server: MCPServer) -> None:
    """Run the server on stdio until the host closes its stdin; this is where `main` blocks."""
    server.run("stdio")


def _refuse(message: str) -> int:
    """Say on stderr, in one line, why the command did not go on, and return its exit code."""
    sys.stderr.write(f"moy-mcp: {message}\n")
    return COULD_NOT_START


def _sentence_of(error: ValidationError) -> str:
    """The sentence of the first setting the environment gave wrong: the validator's own when it raised one, else the field's. Neither names the value."""
    first = error.errors()[0]
    raised = first.get("ctx", {}).get("error")
    return str(raised) if raised is not None else first["msg"]
