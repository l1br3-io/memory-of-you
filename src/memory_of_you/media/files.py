"""A medium's bytes, bounded: read once, digested, and never written anywhere. The first bytes name a photo (SPEC-telegram-media.md, Behaviours 8 and 9)."""

import hashlib
import os
from pathlib import Path
from typing import NamedTuple

from memory_of_you.ingest.settings import IngestSettings
from memory_of_you.media import Left
from memory_of_you.media.paths import medium_path

# The read goes through one bounded block, so a file that grew between the
# validation and the open is never taken past the cap and one byte.
BLOCK = 65536


class Medium(NamedTuple):
    """A medium's bytes and their digest; the bytes live in memory alone."""

    data: bytes
    sha256: str


def read_medium(folder: Path, path: str, settings: IngestSettings) -> Medium:
    """A medium's bytes under the folder, validated first, opened with no link followed and read to the cap and one byte: more is `too large`, an error at the open or the read is `unreadable`, and the digest is SHA-256 of the bytes."""
    medium = medium_path(folder, path)
    limit = settings.files_max_bytes + 1
    try:
        handle = os.open(medium, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        raise Left("unreadable") from None
    try:
        data = bytearray()
        while len(data) < limit:
            block = os.read(handle, min(BLOCK, limit - len(data)))
            if not block:
                break
            data.extend(block)
    except OSError:
        raise Left("unreadable") from None
    finally:
        os.close(handle)
    if len(data) > settings.files_max_bytes:
        raise Left("too large")
    return Medium(bytes(data), hashlib.sha256(data).hexdigest())


def image_type(data: bytes) -> str | None:
    """The image type the first bytes name: `jpeg`, `png`, `gif` or `webp`, whose mark sits at offset 8; anything else names no type."""
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data.startswith(b"\x89\x50\x4e\x47"):
        return "png"
    if data.startswith(b"\x47\x49\x46\x38"):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None
