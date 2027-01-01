"""Tests for memory_of_you.api.token: the token file is made once, read at every start after, and a file that holds no token stops the start without saying what it holds."""

import json
import logging
import os
import secrets
import stat
import subprocess
import sys
import traceback
from pathlib import Path

import pytest

from memory_of_you.api.token import (
    TOKEN_FILE_NAME,
    TokenError,
    ensure_token,
    read_token,
)
from tests.memory_of_you.api.test_logging import written_by_the_app

LOGGER = "memory_of_you.api.token"
MARKER = "marker-7f3a"
RULE = "one line of 1 to 512 ASCII characters with no space and no control character"
ON_POSIX = pytest.mark.skipif(
    os.name != "posix", reason="the mode of a file is read as POSIX has it"
)


def token_file(data_dir: Path) -> Path:
    return data_dir / TOKEN_FILE_NAME


def the_printout(error: BaseException) -> str:
    """What the server prints when its start fails: the traceback the router sends, which holds the error's type and its message."""
    return "".join(traceback.format_exception(error))


@pytest.fixture
def making(monkeypatch) -> dict:
    """What making the token file asked of the system: each file `os.open` made, each `os.fsync`, and what `secrets.token_urlsafe` was asked and answered."""
    real_open, real_fsync, real_urlsafe = os.open, os.fsync, secrets.token_urlsafe
    asked: dict = {"opened": [], "fsynced": [], "tokens": []}

    def opening(path, flags, mode=0o777, *, dir_fd=None):
        descriptor = real_open(path, flags, mode, dir_fd=dir_fd)
        asked["opened"].append((os.fspath(path), flags, mode, descriptor))
        return descriptor

    def syncing(descriptor):
        asked["fsynced"].append(descriptor)
        real_fsync(descriptor)

    def drawing(nbytes=None):
        token = real_urlsafe(nbytes)
        asked["tokens"].append((nbytes, token))
        return token

    monkeypatch.setattr(os, "open", opening)
    monkeypatch.setattr(os, "fsync", syncing)
    monkeypatch.setattr(secrets, "token_urlsafe", drawing)
    return asked


# ---- The first test of the area ----


def test_a_file_that_holds_no_token_stops_the_start_without_saying_what_it_holds(
    api,
):
    token_file(api.data_dir).write_text(f"{MARKER} with a space")

    with pytest.raises(TokenError) as stopped, api.serving():
        pass  # the server never serves

    printed = the_printout(stopped.value)
    assert str(token_file(api.data_dir)) in printed
    assert RULE in printed
    assert MARKER not in printed


# ---- Made once ----


def test_a_start_on_an_empty_data_directory_makes_the_token_file(api):
    with api.serving() as client:
        assert client.get("/api/health").status_code == 200

    assert token_file(api.data_dir).is_file()


def test_building_the_app_makes_no_token_file_and_only_starting_it_does(api):
    api.build()

    assert not token_file(api.data_dir).exists()


@ON_POSIX
def test_the_token_file_is_made_to_be_written_once_and_read_by_the_owner_alone(
    api, making
):
    with api.serving():
        pass

    path = str(token_file(api.data_dir))
    ((opened, flags, mode, _),) = [call for call in making["opened"] if call[0] == path]
    assert opened == path
    assert flags == os.O_WRONLY | os.O_CREAT | os.O_EXCL
    assert mode == 0o600
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600


def test_the_token_file_holds_32_random_bytes_as_43_characters_and_nothing_more(
    api, making
):
    with api.serving():
        pass

    ((nbytes, drawn),) = making["tokens"]
    assert nbytes == 32
    content = token_file(api.data_dir).read_bytes()
    assert content == drawn.encode("ascii")
    assert len(content) == 43


def test_the_token_file_is_written_to_disk_as_it_is_made(api, making):
    with api.serving():
        pass

    path = str(token_file(api.data_dir))
    ((_, _, _, descriptor),) = [call for call in making["opened"] if call[0] == path]
    assert descriptor in making["fsynced"]


def test_ensure_token_makes_the_file_once_then_reads_it(tmp_path, making):
    first = ensure_token(tmp_path)
    before = token_file(tmp_path).stat()

    second = ensure_token(tmp_path)

    assert second == first
    assert read_token(tmp_path) == first
    after = token_file(tmp_path).stat()
    assert (after.st_ino, after.st_mtime_ns) == (before.st_ino, before.st_mtime_ns)
    assert [call[0] for call in making["opened"]] == [str(token_file(tmp_path))]
    assert len(making["tokens"]) == 1


def test_a_second_start_up_on_the_same_directory_serves_and_leaves_the_file_as_it_was(
    api,
):
    with api.serving():
        pass
    path = token_file(api.data_dir)
    before = path.stat()
    token = read_token(api.data_dir)

    with api.serving() as client:
        assert client.get("/api/health").status_code == 200

    after = path.stat()
    assert read_token(api.data_dir) == token
    assert (after.st_ino, after.st_mtime_ns, after.st_size) == (
        before.st_ino,
        before.st_mtime_ns,
        before.st_size,
    )


# ---- What the file may hold ----

ACCEPTED = [
    ("one character", "a", "a"),
    ("43 characters, as a made token has", "z" * 43, "z" * 43),
    ("512 characters", "x" * 512, "x" * 512),
    ("one line break at the end", "token\n", "token"),
    ("one Windows line break at the end", "token\r\n", "token"),
    ("one carriage return at the end", "token\r", "token"),
]

REFUSED = [
    ("an empty file", ""),
    ("only a line break", "\n"),
    ("a space inside", f"two {MARKER} words"),
    ("a space at the start", f" {MARKER}"),
    ("a space at the end", f"{MARKER} "),
    ("a tab inside", f"a\t{MARKER}"),
    ("a character outside ASCII", "tökén"),
    ("two lines", f"first\n{MARKER}"),
    ("two line breaks at the end", "token\n\n"),
    ("513 characters", "x" * 513),
]

READERS = [ensure_token, read_token]


@pytest.mark.parametrize("reader", READERS, ids=["ensure_token", "read_token"])
@pytest.mark.parametrize(
    "content, token",
    [row[1:] for row in ACCEPTED],
    ids=[row[0] for row in ACCEPTED],
)
def test_one_line_of_printable_ascii_is_a_token(tmp_path, reader, content, token):
    token_file(tmp_path).write_bytes(content.encode("ascii"))

    assert reader(tmp_path) == token


@pytest.mark.parametrize("reader", READERS, ids=["ensure_token", "read_token"])
@pytest.mark.parametrize(
    "content", [row[1] for row in REFUSED], ids=[row[0] for row in REFUSED]
)
def test_anything_else_in_the_file_is_refused_naming_the_path_and_the_rule_only(
    tmp_path, reader, content
):
    token_file(tmp_path).write_bytes(content.encode("utf-8"))

    with pytest.raises(TokenError) as refused:
        reader(tmp_path)

    message = str(refused.value)
    assert str(token_file(tmp_path)) in message
    assert RULE in message
    assert MARKER not in message
    assert token_file(tmp_path).read_bytes() == content.encode("utf-8")  # as it was


@pytest.mark.parametrize("reader", READERS, ids=["ensure_token", "read_token"])
def test_a_directory_in_the_place_of_the_token_file_is_refused_and_left_as_it_is(
    tmp_path, reader
):
    token_file(tmp_path).mkdir()

    with pytest.raises(TokenError) as refused:
        reader(tmp_path)

    assert str(token_file(tmp_path)) in str(refused.value)
    assert token_file(tmp_path).is_dir()


def test_read_token_never_makes_the_file(tmp_path):
    with pytest.raises(TokenError):
        read_token(tmp_path)

    assert list(tmp_path.iterdir()) == []


# ---- A symbolic link at the path ----


@ON_POSIX
def test_a_link_to_a_file_holding_a_token_is_read_like_any_other_and_left_as_it_is(
    tmp_path,
):
    kept = tmp_path / "kept" / "the-token"
    kept.parent.mkdir()
    kept.write_text("a-token-kept-elsewhere")
    before = kept.stat()
    link = token_file(tmp_path)
    link.symlink_to(kept)

    assert ensure_token(tmp_path) == "a-token-kept-elsewhere"
    assert read_token(tmp_path) == "a-token-kept-elsewhere"
    assert link.is_symlink()
    assert os.readlink(link) == str(kept)
    assert kept.read_text() == "a-token-kept-elsewhere"
    assert kept.stat().st_mtime_ns == before.st_mtime_ns


@ON_POSIX
def test_a_link_that_points_at_nothing_stops_the_start_and_is_left_as_it_is(api):
    nowhere = api.data_dir / "nowhere"
    link = token_file(api.data_dir)
    link.symlink_to(nowhere)

    with pytest.raises(TokenError) as stopped, api.serving():
        pass

    assert str(link) in str(stopped.value)
    assert link.is_symlink()
    assert os.readlink(link) == str(nowhere)
    assert not nowhere.exists()


# ---- A file others can read ----


@ON_POSIX
@pytest.mark.parametrize(
    "mode", [0o640, 0o604, 0o644], ids=["group can read", "other can read", "both"]
)
def test_a_token_file_others_can_read_makes_one_warning_and_the_server_serves(
    api, caplog, mode
):
    ensure_token(api.data_dir)
    os.chmod(token_file(api.data_dir), mode)

    with (
        caplog.at_level(logging.DEBUG, logger="memory_of_you"),
        api.serving() as client,
    ):
        assert client.get("/api/health").status_code == 200

    records = [record for record in caplog.records if record.name == LOGGER]
    (warning,) = records
    assert warning.levelno == logging.WARNING
    assert f"mode={mode:04o}" in warning.getMessage()
    assert not any(
        read_token(api.data_dir) in record.getMessage()
        for record in written_by_the_app(caplog)
    )


def test_a_token_file_the_owner_alone_can_read_makes_no_warning(api, caplog):
    with caplog.at_level(logging.DEBUG, logger="memory_of_you"), api.serving():
        pass

    assert [record for record in caplog.records if record.name == LOGGER] == []


# ---- What the module loads ----


def test_the_token_module_loads_without_the_app_and_the_graph_stack():
    # One child interpreter, asked what the import added to what the
    # interpreter had loaded already, outside the standard library.
    code = """
import json, sys
before = set(sys.modules)
import memory_of_you.api.token
added = set(sys.modules) - before
not_stdlib = sorted(m for m in added if m.split('.')[0] not in sys.stdlib_module_names)
heavy = sorted(m for m in sys.modules if m.split('.')[0] in ('graphiti_core', 'posthog', 'openai', 'numpy'))
print(json.dumps({"not_stdlib": not_stdlib, "heavy": heavy}))
"""
    run = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert run.returncode == 0, run.stderr
    seen = json.loads(run.stdout)
    assert seen["not_stdlib"] == [
        "memory_of_you",
        "memory_of_you.api",
        "memory_of_you.api.token",
        "memory_of_you.errors",
    ]
    assert seen["heavy"] == []


# ---- The same under the wildcard bind ----

WILDCARD = "0.0.0.0"


def test_under_the_wildcard_bind_a_file_that_holds_no_token_stops_the_start_without_saying_what_it_holds(
    api,
):
    token_file(api.data_dir).write_text(f"{MARKER} with a space")

    with (
        pytest.raises(TokenError) as stopped,
        api.serving(api.settings(serve_host=WILDCARD)),
    ):
        pass  # the server never serves

    printed = the_printout(stopped.value)
    assert str(token_file(api.data_dir)) in printed
    assert RULE in printed
    assert MARKER not in printed


@ON_POSIX
def test_under_the_wildcard_bind_a_link_that_points_at_nothing_stops_the_start_and_is_left_as_it_is(
    api,
):
    nowhere = api.data_dir / "nowhere"
    link = token_file(api.data_dir)
    link.symlink_to(nowhere)

    with (
        pytest.raises(TokenError) as stopped,
        api.serving(api.settings(serve_host=WILDCARD)),
    ):
        pass

    assert str(link) in str(stopped.value)
    assert link.is_symlink()
    assert os.readlink(link) == str(nowhere)
    assert not nowhere.exists()


def test_under_the_wildcard_bind_a_start_on_an_empty_data_directory_makes_the_token_and_serves(
    api,
):
    assert not token_file(api.data_dir).exists()  # an empty data directory

    with api.serving(api.settings(serve_host=WILDCARD)) as client:
        assert client.get("/api/health").status_code == 200

    assert token_file(api.data_dir).is_file()
