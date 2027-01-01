"""The sources this build knows. The type a source is, and the helpers around it, live in `source.py`, so a real source can import the type without this registry (SPEC-local-files.md, Task 2)."""

from memory_of_you.ingest.episodes import TELEGRAM_ID, TELEGRAM_TITLE
from memory_of_you.ingest.journal import export_fingerprint
from memory_of_you.ingest.source import Source
from memory_of_you.telegram_export import load_export

TELEGRAM = Source(
    TELEGRAM_ID, "Telegram", TELEGRAM_TITLE, load_export, export_fingerprint
)
# What the command line accepts. It holds Telegram alone until the module that
# adds a second source.
KNOWN: tuple[Source, ...] = (TELEGRAM,)
