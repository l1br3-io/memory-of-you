"""What ties a journal to one folder: the files that gave text, by id, kind, pieces and the digest of their text, then what the reading was read with (decision 10). A touched file, a copied folder or a re-synced one changes nothing."""

import hashlib
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    # Annotations alone: see folder.py for why this is not a module import.
    from memory_of_you.ingest.source import Reading


def folder_fingerprint(folder: Path, reading: "Reading") -> str:
    """The fingerprint of one folder's reading: for each file that gave text, its id, its kind, the number of its pieces and a digest of their text, the files in id order, then the reader's version and the two settings the reading was read with. The path itself is in nothing but its id, which is a digest of it."""
    segments = []
    for document in sorted(reading.export.chats, key=lambda chat: chat.id):
        pieces = reading.export.messages(document.id)
        digest = hashlib.sha256(
            "\n".join(piece.text for piece in pieces).encode("utf-8")
        ).hexdigest()
        segments.append(f"{document.id}:{document.kind}:{len(pieces)}:{digest[:16]}")
    return ";".join([*segments, *reading.read_with])
