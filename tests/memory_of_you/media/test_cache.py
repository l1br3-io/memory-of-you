"""The media cache (SPEC-telegram-media.md, Task 8): put and get by key, the rollback mode that a dry run can read and leave untouched, and every open that cannot be a cache refused.

The killed writer is a child interpreter the test starts, which exits inside
a transaction; nothing about a real run's timing is claimed beyond that.
"""

import sqlite3
import subprocess
import sys
from os import environ
from pathlib import Path

import pytest

from memory_of_you.media import MEDIA_READER_VERSION, MediaError
from memory_of_you.media.cache import MediaCache, text_key

TABLE = (
    "CREATE TABLE IF NOT EXISTS texts"
    " (key TEXT PRIMARY KEY, text TEXT NOT NULL, made_at TEXT NOT NULL)"
)

# The killed writer: one row committed, then a transaction large enough to
# spill its pages, which the process never comes out of, killed hard inside
# it so a hot -journal stays behind.
KILLER = """
import os, sqlite3, sys
connection = sqlite3.connect(sys.argv[1])
connection.execute("CREATE TABLE IF NOT EXISTS texts (key TEXT PRIMARY KEY, text TEXT NOT NULL, made_at TEXT NOT NULL)")
connection.execute("INSERT INTO texts VALUES ('kept', 'before the kill', '2027-01-01T00:00:00')")
connection.commit()
connection.executemany(
    "INSERT INTO texts VALUES (?, ?, '2027-01-01T00:00:01')",
    ((f"lost-{n}", "inside the kill " * 60) for n in range(4000)),
)
os._exit(9)
"""


@pytest.fixture(autouse=True)
def no_moy_variables(monkeypatch):
    """No MOY_* variable leaks in from the shell."""
    for name in list(environ):
        if name.startswith("MOY_"):
            monkeypatch.delenv(name)


def _cache(tmp_path: Path) -> Path:
    return tmp_path / "media-cache.db"


def _killed(tmp_path: Path) -> Path:
    """A cache a killed writer left its `-journal` beside."""
    cache = _cache(tmp_path)
    script = tmp_path / "killer.py"
    script.write_text(KILLER)
    killed = subprocess.run(
        [sys.executable, "-I", str(script), str(cache)], check=False, timeout=30
    )
    assert killed.returncode == 9  # killed inside the transaction, by os._exit
    assert cache.with_name(cache.name + "-journal").is_file()
    return cache


def test_put_and_get_round_trip_and_overwrite(tmp_path):
    cache = MediaCache(_cache(tmp_path))

    assert cache.put("k1", "a transcript")
    assert cache.put("k2", "a description")
    assert cache.get("k1") == "a transcript"
    assert cache.get("k2") == "a description"
    assert cache.put("k1", "another transcript")
    assert cache.get("k1") == "another transcript"
    assert cache.get("absent") is None
    cache.close()


def test_the_rollback_mode_is_what_the_file_says(tmp_path):
    cache_path = _cache(tmp_path)
    cache = MediaCache(cache_path)
    cache.put("k1", "text")
    mode = cache._connection.execute("PRAGMA journal_mode").fetchone()[0]
    cache.close()

    assert mode == "delete"
    assert cache_path.is_file()
    assert sorted(entry.name for entry in tmp_path.iterdir()) == ["media-cache.db"]


def test_keys_differ_by_what_read_the_file_and_by_kind_and_digest():
    digest = "a" * 64

    assert text_key("voice", "reader-one", digest) == text_key(
        "voice", "reader-one", digest
    )
    assert text_key("voice", "reader-one", digest) != text_key(
        "voice", "reader-two", digest
    )
    assert text_key("voice", "reader-one", digest) != text_key(
        "photo", "reader-one", digest
    )
    assert text_key("voice", "reader-one", digest) != text_key(
        "voice", "reader-one", "b" * 64
    )
    assert len(text_key("voice", "reader-one", digest)) == 64
    assert MEDIA_READER_VERSION == "1"


def test_a_read_only_open_reads_and_leaves_the_bytes_as_they_were(tmp_path):
    cache_path = _cache(tmp_path)
    maker = MediaCache(cache_path)
    maker.put("k1", "kept")
    maker.close()
    before = cache_path.read_bytes()

    cache = MediaCache(cache_path, read_only=True)
    assert cache.get("k1") == "kept"
    assert cache.put("k2", "refused") is False
    cache.close()

    assert cache_path.read_bytes() == before
    assert sorted(entry.name for entry in tmp_path.iterdir()) == ["media-cache.db"]


def test_a_read_only_open_in_a_directory_no_run_can_write_to(tmp_path):
    cache_path = _cache(tmp_path)
    maker = MediaCache(cache_path)
    maker.put("k1", "kept")
    maker.close()
    before = cache_path.read_bytes()
    (tmp_path).chmod(0o500)
    try:
        cache = MediaCache(cache_path, read_only=True)
        assert cache.get("k1") == "kept"
        assert cache.put("k2", "refused") is False
        cache.close()
    finally:
        (tmp_path).chmod(0o700)

    assert cache_path.read_bytes() == before
    assert sorted(entry.name for entry in tmp_path.iterdir()) == ["media-cache.db"]


def test_a_file_that_is_no_database_is_no_cache(tmp_path):
    cache_path = _cache(tmp_path)
    cache_path.write_bytes(b"plain text, no database at all")

    with pytest.raises(MediaError) as read_write:
        MediaCache(cache_path)
    with pytest.raises(MediaError) as read_only:
        MediaCache(cache_path, read_only=True)

    assert read_write.value.code == "MEDIA_CACHE_UNAVAILABLE"
    assert read_only.value.code == "MEDIA_CACHE_UNAVAILABLE"


def test_a_new_cache_in_a_directory_no_run_can_write_to_is_refused(tmp_path):
    sealed = tmp_path / "sealed"
    sealed.mkdir()
    sealed.chmod(0o500)
    try:
        with pytest.raises(MediaError) as raised:
            MediaCache(sealed / "media-cache.db")
    finally:
        sealed.chmod(0o700)

    assert raised.value.code == "MEDIA_CACHE_UNAVAILABLE"


def test_a_row_that_cannot_be_written_changes_nothing(tmp_path):
    cache_path = _cache(tmp_path)
    maker = MediaCache(cache_path)
    maker.put("k1", "kept")
    maker.close()
    cache_path.parent.chmod(0o500)
    try:
        cache = MediaCache(cache_path)
        assert cache.put("k2", "refused") is False
        assert cache.get("k1") == "kept"
        cache.close()
    finally:
        cache_path.parent.chmod(0o700)


def test_a_killed_writer_is_refused_read_only_and_rolled_back_read_write(tmp_path):
    cache_path = _killed(tmp_path)

    with pytest.raises(MediaError) as raised:
        MediaCache(cache_path, read_only=True)
    assert raised.value.code == "MEDIA_CACHE_UNAVAILABLE"

    cache = MediaCache(cache_path)
    assert cache.get("kept") == "before the kill"
    assert cache.get("lost-1") is None
    cache.close()
    assert not cache_path.with_name(cache_path.name + "-journal").exists()


def test_a_cache_the_test_makes_by_hand_round_trips_through_the_schema(tmp_path):
    cache_path = _cache(tmp_path)
    connection = sqlite3.connect(cache_path)
    connection.execute(TABLE)
    with connection:
        connection.execute(
            "INSERT INTO texts (key, text, made_at) VALUES ('k', 'v', 't')"
        )
    connection.close()

    cache = MediaCache(cache_path, read_only=True)
    assert cache.get("k") == "v"
    cache.close()
