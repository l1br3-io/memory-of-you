"""The caller token: the file that holds it, made once and read at every start after (only this module opens it), and how a request carries it."""

import hmac
import logging
import os
import secrets
import stat
from pathlib import Path

from memory_of_you.errors import MoyError

LOGGER = logging.getLogger(__name__)

TOKEN_FILE_NAME = "api-token"
TOKEN_BYTES = 32
LONGEST_TOKEN = 512
OWNER_ONLY = 0o600
RULE = "one line of 1 to 512 ASCII characters with no space and no control character"
START_AGAIN = "Delete the file and start again: a new token is made."


class TokenError(MoyError):
    """Raised with the path and the rule that failed; never with what the file holds."""


def _wrong_with(token: str) -> str | None:
    """What keeps `token` from being a token, in words that hold none of it; None for a token."""
    if not token:
        return "is empty"
    if len(token) > LONGEST_TOKEN:
        return f"is longer than {LONGEST_TOKEN} characters"
    for char in token:
        if char == " ":
            return "holds a space"
        if char == "\n":
            return "holds more than one line"
        if ord(char) < 0x20 or ord(char) == 0x7F:
            return "holds a control character"
    return None


def _invalid(path: Path, wrong: str) -> TokenError:
    return TokenError(
        "TOKEN_FILE_INVALID",
        f"The token file {path} {wrong}. It must hold {RULE}.",
        f"{START_AGAIN} Or write into it {RULE}.",
    )


def _read(path: Path) -> str:
    """The token as the file at `path` holds it, checked against the rule."""
    try:
        # Read as text, which turns each of the three line breaks into the
        # one this code knows, `\n`.
        content = path.read_text(encoding="ascii")
    except UnicodeDecodeError:
        raise _invalid(path, "holds a character outside ASCII") from None
    except OSError as error:
        raise TokenError(
            "TOKEN_FILE_UNREADABLE",
            f"The token file {path} cannot be read ({type(error).__name__}).",
            f"Make it a file the owner can read. {START_AGAIN}",
        ) from None
    token = content.removesuffix("\n")
    wrong = _wrong_with(token)
    if wrong is not None:
        raise _invalid(path, wrong)
    return token


def _made(path: Path) -> str:
    """A new token, written to a file made now; `TokenError` when the file cannot be made or written, `FileExistsError` when there is one already."""
    token = secrets.token_urlsafe(TOKEN_BYTES)
    try:
        # `O_EXCL` with `O_CREAT` makes the file fail to open when anything
        # is at the path, a symbolic link included, so nothing is replaced
        # and nothing is written through.
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, OWNER_ONLY)
    except FileExistsError:
        raise
    except OSError as error:
        raise TokenError(
            "TOKEN_FILE_NOT_MADE",
            f"The token file {path} could not be made ({type(error).__name__}).",
            "Check that the data directory is there and is the owner's.",
        ) from None
    try:
        os.write(descriptor, token.encode("ascii"))
        os.fsync(descriptor)
    except OSError as error:
        raise TokenError(
            "TOKEN_FILE_NOT_MADE",
            f"The token file {path} could not be written ({type(error).__name__}).",
            START_AGAIN,
        ) from None
    finally:
        os.close(descriptor)
    return token


def _warn_when_others_can_read(path: Path) -> None:
    mode = stat.S_IMODE(os.stat(path).st_mode)
    if mode & 0o077:
        LOGGER.warning("api.startup token_file=%s mode=%04o", TOKEN_FILE_NAME, mode)


def ensure_token(data_dir: Path) -> str:
    """The installation's caller token: the one the token file holds, or a new one in a file made now.

    A file that cannot be made, or that holds no token, raises `TokenError`.
    """
    path = Path(data_dir) / TOKEN_FILE_NAME
    if os.path.lexists(path):
        token = _read(path)
    else:
        try:
            token = _made(path)
        except FileExistsError:  # made between the look and the open: that one
            token = _read(path)
    if os.name == "posix":
        _warn_when_others_can_read(path)
    return token


def read_token(data_dir: Path) -> str:
    """The caller token as the token file holds it, and nothing made; no file, or one that holds no token, raises `TokenError`."""
    return _read(Path(data_dir) / TOKEN_FILE_NAME)


# ---- What the door reads off a request ----

SCHEME = b"bearer"


def credentials_in(values: list[bytes]) -> bytes | None:
    """What follows the scheme in the one `Authorization` header there is, trimmed of spaces; None when there is nothing that could be the token.

    Nothing means: more than one such header, a scheme other than Bearer in
    any of its cases, no space after the scheme, or nothing but spaces.
    """
    if len(values) != 1:
        return None
    scheme, space, credentials = values[0].partition(b" ")
    if not space or scheme.lower() != SCHEME:
        return None
    return credentials.strip(b" ") or None


def is_the_token(credentials: bytes | None, token: str | None) -> bool:
    """Whether `credentials` is the caller token, in a comparison whose time does not follow where the two first differ; nothing is, until the token is read."""
    if credentials is None or token is None:
        return False
    return hmac.compare_digest(credentials, token.encode("utf-8"))
