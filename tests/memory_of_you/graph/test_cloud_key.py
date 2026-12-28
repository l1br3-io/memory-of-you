"""Tests for memory_of_you.graph.cloud_key: the one reader of the key file, which the owner makes by hand and the project never writes."""

import logging
import os
import traceback
from pathlib import Path

import pytest

from memory_of_you.graph import cloud_key
from memory_of_you.graph.cloud_key import (
    KEY_FILE_NAME,
    RULE,
    KeyFileError,
    key_file,
    read_key,
)

LOGGER = "memory_of_you.graph.cloud_key"
MARKER = "MARKER-key-9c2e"
ON_POSIX = pytest.mark.skipif(
    os.name != "posix", reason="the mode of a file is read as POSIX has it"
)
NOT_ROOT = pytest.mark.skipif(
    os.name == "posix" and os.geteuid() == 0,
    reason="root reads a file whatever its mode says",
)


@pytest.fixture(autouse=True)
def nothing_warned_yet(monkeypatch):
    """The once-per-process warnings start over for each test."""
    monkeypatch.setattr(cloud_key, "_warned_rules", set())
    monkeypatch.setattr(cloud_key, "_mode_warned", False)


def write(data_dir: Path, content: str) -> Path:
    path = key_file(data_dir)
    path.write_text(content, encoding="ascii")
    path.chmod(0o600)
    return path


def everything_printed(error: BaseException) -> str:
    """What a traceback of `error` prints, its cause's and its context's included."""
    return "".join(traceback.format_exception(error))


def records_of(caplog) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == LOGGER and record.levelno == logging.WARNING
    ]


# ---- The first test of the area ----


def a_symbolic_link(data_dir: Path) -> None:
    elsewhere = data_dir / "elsewhere"
    write(data_dir, f"{MARKER} elsewhere")
    elsewhere.write_text(f"{MARKER} through a link", encoding="ascii")
    key_file(data_dir).unlink()
    key_file(data_dir).symlink_to(elsewhere)


def a_directory(data_dir: Path) -> None:
    key_file(data_dir).mkdir()


def two_lines(data_dir: Path) -> None:
    write(data_dir, f"{MARKER} first\n{MARKER} second\n")


def five_hundred_and_thirteen(data_dir: Path) -> None:
    write(data_dir, (f"{MARKER}{'k' * 513}")[:513])


def a_space(data_dir: Path) -> None:
    write(data_dir, f"{MARKER} with a space")


def a_byte_above_127(data_dir: Path) -> None:
    path = key_file(data_dir)
    path.write_bytes(f"{MARKER} \xff".encode("latin-1"))
    path.chmod(0o600)


def an_empty_file(data_dir: Path) -> None:
    write(data_dir, "")


BROKEN = [
    pytest.param(a_symbolic_link, "not_a_regular_file", id="a symbolic link"),
    pytest.param(a_directory, "not_a_regular_file", id="a directory"),
    pytest.param(two_lines, "not_one_line", id="two lines"),
    pytest.param(five_hundred_and_thirteen, "too_long", id="513 characters"),
    pytest.param(a_space, "bad_characters", id="a space"),
    pytest.param(a_byte_above_127, "bad_characters", id="a byte above 127"),
    pytest.param(an_empty_file, "bad_characters", id="an empty file"),
]


@pytest.mark.parametrize(("how", "rule"), BROKEN)
def test_a_key_file_that_breaks_a_rule_gives_its_rule_and_names_the_path_and_the_rule_only(
    tmp_path, how, rule
):
    how(tmp_path)

    with pytest.raises(KeyFileError) as refused:
        read_key(tmp_path)

    error = refused.value
    assert error.rule == rule
    printed = str(error)
    assert str(key_file(tmp_path)) in printed
    assert rule in printed
    assert RULE in printed
    assert MARKER not in printed
    assert MARKER not in everything_printed(error)


# ---- Absent, and nothing made ----


def test_an_absent_key_file_gives_absent_and_nothing_is_made(tmp_path):
    with pytest.raises(KeyFileError) as refused:
        read_key(tmp_path)

    assert refused.value.rule == "absent"
    assert list(tmp_path.iterdir()) == []


def test_a_missing_data_directory_is_an_absent_key_file_and_is_not_made(tmp_path):
    data_dir = tmp_path / "not" / "there"

    with pytest.raises(KeyFileError) as refused:
        read_key(data_dir)

    assert refused.value.rule == "absent"
    assert not data_dir.exists()


def test_a_dangling_symbolic_link_is_not_a_regular_file(tmp_path):
    key_file(tmp_path).symlink_to(tmp_path / "nowhere")

    with pytest.raises(KeyFileError) as refused:
        read_key(tmp_path)

    assert refused.value.rule == "not_a_regular_file"


@NOT_ROOT
def test_a_file_the_owner_cannot_read_is_unreadable(tmp_path):
    path = write(tmp_path, MARKER)
    path.chmod(0o000)

    with pytest.raises(KeyFileError) as refused:
        read_key(tmp_path)

    assert refused.value.rule == "unreadable"
    assert MARKER not in str(refused.value)


# ---- What passes ----


@pytest.mark.parametrize(
    "content", [MARKER, f"{MARKER}\n", f"{MARKER}\r\n", "k" * 512, f"{'k' * 512}\n"]
)
def test_one_line_of_1_to_512_ascii_characters_passes_with_or_without_one_line_break(
    tmp_path, content
):
    write(tmp_path, content)

    assert read_key(tmp_path) == content.rstrip("\r\n")


@pytest.mark.parametrize(
    "content",
    [
        f"{MARKER} first\n{MARKER} second",
        f"{MARKER}\ttab",
        f"{MARKER}\x07bell",
        f"{MARKER}\x7f",
    ],
    ids=["no line break at the end", "a tab", "a control character", "del"],
)
def test_the_other_ways_a_line_breaks_the_rule(tmp_path, content):
    rule = "not_one_line" if "\n" in content else "bad_characters"
    write(tmp_path, content)

    with pytest.raises(KeyFileError) as refused:
        read_key(tmp_path)

    assert refused.value.rule == rule
    assert MARKER not in str(refused.value)


# ---- The warnings ----


@ON_POSIX
@pytest.mark.parametrize("mode", [0o640, 0o604, 0o666, 0o670])
def test_a_key_file_others_can_read_or_write_is_warned_of_once_per_process(
    tmp_path, caplog, mode
):
    path = write(tmp_path, MARKER)
    path.chmod(mode)
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        for _ in range(3):
            read_key(tmp_path)

    assert records_of(caplog) == [f"cloud.key_file={KEY_FILE_NAME} mode={mode:04o}"]


@ON_POSIX
def test_a_key_file_for_the_owner_alone_is_not_warned_of(tmp_path, caplog):
    write(tmp_path, MARKER)
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        read_key(tmp_path)

    assert records_of(caplog) == []


@pytest.mark.parametrize(("how", "rule"), BROKEN)
def test_a_rule_is_warned_of_once_per_process_per_rule(tmp_path, caplog, how, rule):
    how(tmp_path)
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        for _ in range(2):
            with pytest.raises(KeyFileError):
                read_key(tmp_path)

    assert records_of(caplog) == [f"cloud.key_file={KEY_FILE_NAME} rule={rule}"]


def test_the_absent_file_is_warned_of_once_too(tmp_path, caplog):
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        for _ in range(2):
            with pytest.raises(KeyFileError):
                read_key(tmp_path)

    assert records_of(caplog) == [f"cloud.key_file={KEY_FILE_NAME} rule=absent"]


def test_each_rule_is_warned_of_on_its_own(tmp_path, caplog):
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        for how in [a_space, two_lines, a_space]:
            how(tmp_path)
            with pytest.raises(KeyFileError):
                read_key(tmp_path)

    assert records_of(caplog) == [
        f"cloud.key_file={KEY_FILE_NAME} rule=bad_characters",
        f"cloud.key_file={KEY_FILE_NAME} rule=not_one_line",
    ]


def test_the_key_file_is_the_one_file_of_the_data_directory_named_so(tmp_path):
    assert KEY_FILE_NAME == "cloud-llm-key"
    assert key_file(tmp_path) == tmp_path / "cloud-llm-key"
