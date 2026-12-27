"""The command line: `moy-backup <destination>`, with the envelope `moy-ingest` uses. A command that cannot begin leaves nothing behind."""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from pydantic import ValidationError

from memory_of_you.backup.copy import make_backup
from memory_of_you.errors import MoyError
from memory_of_you.guard import prepare_process
from memory_of_you.ingest import IngestSettings

MADE = 0
REFUSED_OWN_RESULT = 1
COULD_NOT_START = 2


def backup(argv: Sequence[str] | None = None) -> int:
    """Run one backup from the command line and return its exit code: 0 when made, 1 when it began and refused its own result, 2 when it could not begin."""
    arguments = _parse(argv)
    try:
        settings = IngestSettings()
    except ValidationError as error:
        return _refuse(
            "A setting has a value it cannot take", f"Check {_refused(error)}"
        )
    try:
        prepare_process(settings)
        make_backup(settings, arguments.destination)
    except MoyError as error:
        return _refuse(error.message, error.hint)
    return MADE


def restore(argv: Sequence[str] | None = None) -> int:
    """`moy-restore` arrives with its own task; the console script names it from here."""
    raise NotImplementedError("the restore command is its own task")


def _parse(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """The command's arguments: the destination, a directory that does not exist yet."""
    parser = argparse.ArgumentParser(
        prog="moy-backup",
        description="Make a consistent, verified copy of the whole data directory.",
    )
    parser.add_argument(
        "destination",
        type=Path,
        help="the new directory the backup becomes",
    )
    return parser.parse_args(argv)


def _refuse(message: str, hint: str) -> int:
    """Say on stderr why a backup could not begin, and return its exit code."""
    print(f"moy-backup: {message}", file=sys.stderr)
    if hint:
        print(f"Hint: {hint}", file=sys.stderr)
    return COULD_NOT_START


def _refused(error: ValidationError) -> str:
    """The environment variables whose values the settings refused, by name: the values themselves are never printed."""
    prefix = IngestSettings.model_config["env_prefix"]
    return ", ".join(
        f"{prefix}{'.'.join(str(part) for part in failed['loc']).upper()}"
        for failed in error.errors()
    )
