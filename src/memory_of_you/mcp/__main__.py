"""`python -m memory_of_you.mcp`: the server on stdio, as `moy-mcp` runs it."""

import sys

from memory_of_you.mcp.cli import main

sys.exit(main())
