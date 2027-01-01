"""A medium's path, validated before anything is opened: the one way a path of the export becomes a file (SPEC-telegram-media.md, Behaviour 9).

A path is data chosen by whoever sent the file, so it is refused unless it
is relative, whole, a regular file, and under the export folder's real
location. Nothing here opens anything.
"""

import os
import stat
from pathlib import Path

from memory_of_you.media import Left


def medium_path(folder: Path, path: str) -> Path:
    """The path under `folder`, or `Left`: `not included` for the exporter's sentence, `not there` for anything that is not a regular file whose real parent is the folder or below it. Each refusal is raised before any open."""
    if path.startswith("("):
        raise Left("not included")
    if not _whole(path):
        raise Left("not there")
    medium = folder / path
    try:
        info = os.lstat(medium)
    except OSError:
        raise Left("not there") from None
    if not stat.S_ISREG(info.st_mode):
        # A link is not one, and a FIFO is never opened, which would wait.
        raise Left("not there")
    if _outside(folder, medium):
        raise Left("not there")
    return medium


def _whole(path: str) -> bool:
    """Whether a path is relative and whole: no absolute start, no empty, `.` or `..` part, and no NUL."""
    if path.startswith("/") or "\x00" in path:
        return False
    return all(part not in ("", ".", "..") for part in path.split("/"))


def _outside(folder: Path, medium: Path) -> bool:
    """Whether the file's real parent is not the folder, resolved, or below it."""
    root = os.path.realpath(folder)
    real_parent = os.path.realpath(os.path.dirname(medium))
    return not _at_or_below(root, real_parent)


def _at_or_below(root: str, candidate: str) -> bool:
    return candidate == root or candidate.startswith(root + os.sep)
