"""The cloud key: the one reader of the file that holds it, which the owner makes by hand and the project never writes."""

import logging
import os
import stat
from pathlib import Path
from typing import Literal

LOGGER = logging.getLogger(__name__)

KEY_FILE_NAME = "cloud-llm-key"
LONGEST_KEY = 512
RULE = "one line of 1 to 512 ASCII characters with no space and no control character"

KeyRule = Literal[
    "absent",
    "not_a_regular_file",
    "unreadable",
    "too_long",
    "not_one_line",
    "bad_characters",
]

# What this process has warned of already: each rule once, the mode once.
_warned_rules: set[str] = set()
_mode_warned = False


class KeyFileError(Exception):
    """The key file is absent or breaks its rule; `.rule` says which.

    The message names the path and the rule, never what the file holds.
    """

    def __init__(self, path: Path, rule: KeyRule) -> None:
        super().__init__(
            f"The key file {path} breaks its rule: {rule}. It must hold {RULE}."
        )
        self.rule = rule


def key_file(data_dir: Path) -> Path:
    """Where the key lives: one file in the data directory."""
    return Path(data_dir) / KEY_FILE_NAME


def _wrong_with(key: str) -> KeyRule | None:
    """What keeps `key` from being a key, as the rule it breaks; None for a key."""
    if not key:
        return "bad_characters"
    if len(key) > LONGEST_KEY:
        return "too_long"
    if "\n" in key:
        return "not_one_line"
    for char in key:
        if char == " " or ord(char) < 0x20 or ord(char) == 0x7F:
            return "bad_characters"
    return None


def _refused(path: Path, rule: KeyRule) -> KeyFileError:
    """The error of one broken rule, with the warning this process gives that rule once."""
    if rule not in _warned_rules:
        _warned_rules.add(rule)
        LOGGER.warning("cloud.key_file=%s rule=%s", KEY_FILE_NAME, rule)
    return KeyFileError(path, rule)


def _warn_when_others_can_read(path: Path, mode_bits: int) -> None:
    """One warning per process when the group or the other bits of the mode are set."""
    global _mode_warned
    if _mode_warned or os.name != "posix":
        return
    mode = stat.S_IMODE(mode_bits)
    if mode & 0o077:
        _mode_warned = True
        LOGGER.warning("cloud.key_file=%s mode=%04o", KEY_FILE_NAME, mode)


def read_key(data_dir: Path) -> str:
    """The key as the file in the data directory holds it, checked against the rule; nothing is made and nothing written.

    `KeyFileError` when the file is absent or breaks its rule.
    """
    path = key_file(data_dir)
    try:
        # Looked at through a link, so that one is seen for what it is.
        mode = path.lstat().st_mode
    except FileNotFoundError:
        raise _refused(path, "absent") from None
    except OSError:
        raise _refused(path, "unreadable") from None
    if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
        raise _refused(path, "not_a_regular_file")
    try:
        # Read as text, which turns each of the three line breaks into the
        # one this code knows, `\n`.
        content = path.read_text(encoding="ascii")
    except UnicodeDecodeError:
        raise _refused(path, "bad_characters") from None
    except OSError:
        raise _refused(path, "unreadable") from None
    key = content.removesuffix("\n")
    wrong = _wrong_with(key)
    if wrong is not None:
        raise _refused(path, wrong)
    _warn_when_others_can_read(path, mode)
    return key
