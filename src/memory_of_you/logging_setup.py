"""Log setup: one line per record, and no library logger can carry content to the console."""

import logging

from memory_of_you.settings import AppSettings

HANDLER_NAME = "memory_of_you"


def setup_logging(settings: AppSettings) -> None:
    """Log one line of time, level, name and message; cut off library loggers that can carry content."""
    root = logging.getLogger()
    if not any(handler.name == HANDLER_NAME for handler in root.handlers):
        handler = logging.StreamHandler()
        handler.name = HANDLER_NAME
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
        )
        root.addHandler(handler)
    root.setLevel(settings.log_level)
    graphiti = logging.getLogger("graphiti_core")
    # Not propagating only protects the root handler: a WARNING or above that
    # no handler took is still printed by logging's lastResort handler.
    graphiti.propagate = False
    graphiti.setLevel(logging.CRITICAL + 1)
    # Each writes a line a request goes by: openai sends through httpx2, whose
    # transport httpcore2 traces each call at DEBUG, and uvicorn's access line
    # carries the path with its query. The MCP SDK writes one at INFO for a
    # failed tool call, with the error's text.
    for name in (
        "openai",
        "httpx",
        "httpcore",
        "httpx2",
        "httpcore2",
        "uvicorn.access",
        "mcp",
    ):
        logging.getLogger(name).setLevel(logging.WARNING)
