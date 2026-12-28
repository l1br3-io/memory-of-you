"""The mcp package: `moy-mcp`, an MCP server on stdio that exposes the ask engine as one read tool."""

from memory_of_you.mcp.cli import main
from memory_of_you.mcp.server import build_server

__all__ = ["build_server", "main"]
