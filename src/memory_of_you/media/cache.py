"""The media cache: `media-cache.db` under the data directory, transcripts and descriptions alone (SPEC-telegram-media.md, Behaviour 15; decision 10).

The cache is made in the rollback mode, SQLite's own, and never in WAL, so
a dry run opens it read-only, reads it whole, and leaves nothing beside it.
It holds text by the digest of the file and of what read it; no audio, no
image, and no path or name ever enters it.
"""

import sqlite3
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

from memory_of_you.media import MEDIA_READER_VERSION, MediaError

# One run uses the cache at a time; a second one is refused, not waited for.
LOCK_WAIT_SECONDS = 0.2
SCHEMA = (
    "CREATE TABLE IF NOT EXISTS texts"
    " (key TEXT PRIMARY KEY, text TEXT NOT NULL, made_at TEXT NOT NULL)"
)


def text_key(kind: str, reader: str, digest: str) -> str:
    """The key a transcript or a description sits under: SHA-256 over the version of the reader, the kind of medium, what read the file and the file's digest, each length-prefixed."""
    parts = (MEDIA_READER_VERSION, kind, reader, digest)
    material = "".join(f"{len(part)}:{part}" for part in parts)
    return sha256(material.encode("utf-8")).hexdigest()


def _unavailable() -> MediaError:
    return MediaError(
        "MEDIA_CACHE_UNAVAILABLE",
        "The media cache cannot be used",
        "Check that the data directory can be written, and that no other"
        " ingest run is open",
    )


class MediaCache:
    """One cache: text by key, made on first use in the rollback mode, read-only opens touching nothing."""

    def __init__(self, path: Path, *, read_only: bool = False) -> None:
        self._path = path
        self._read_only = read_only
        connection = None
        try:
            if read_only:
                connection = sqlite3.connect(
                    path.as_uri() + "?mode=ro",
                    uri=True,
                    timeout=LOCK_WAIT_SECONDS,
                    # One read at a time, on whichever thread the step runs it.
                    check_same_thread=False,
                )
                # The probe is the open: SQLite refuses a file that is no
                # database and a hot journal at the first read, not at the connect.
                connection.execute("SELECT COUNT(*) FROM texts").fetchone()
            else:
                # Made on first use, as the journal is: the data directory is
                # made for it, and one no run can write to is refused here.
                path.parent.mkdir(parents=True, exist_ok=True)
                connection = sqlite3.connect(
                    path,
                    timeout=LOCK_WAIT_SECONDS,
                    check_same_thread=False,
                )
                # The rollback mode is SQLite's own; WAL is never set (decision 10).
                # This first write rolls back whatever a killed run left hot.
                connection.execute(SCHEMA)
        except (OSError, sqlite3.Error):
            if connection is not None:
                connection.close()
            raise _unavailable() from None
        self._connection = connection

    def get(self, key: str) -> str | None:
        """The text under `key`, or `None` when the cache holds none; a cache that cannot be read is no cache."""
        try:
            row = self._connection.execute(
                "SELECT text FROM texts WHERE key = ?", (key,)
            ).fetchone()
        except sqlite3.Error:
            raise _unavailable() from None
        return None if row is None else str(row[0])

    def put(self, key: str, text: str) -> bool:
        """`text` under `key`, over what was there; `False` when the row could not be written, which changes nothing in the run."""
        try:
            with self._connection:
                self._connection.execute(
                    "INSERT INTO texts (key, text, made_at) VALUES (?, ?, ?)"
                    " ON CONFLICT (key) DO UPDATE SET text = excluded.text,"
                    " made_at = excluded.made_at",
                    (key, text, datetime.now(UTC).isoformat(timespec="seconds")),
                )
        except sqlite3.Error:
            return False
        return True

    def close(self) -> None:
        """Releases the cache; the file stays as it is."""
        self._connection.close()
