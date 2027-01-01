"""The walk: a folder of the owner's own files, read whole or not at all, every entry accounted for. What is never read is counted by its reason, and nothing printed, logged or journalled holds a path, a name or a text."""

import os
import posixpath
import stat
import unicodedata
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING

from memory_of_you.errors import MoyError
from memory_of_you.files import KINDS, READER_VERSION, SKIPPED_REASONS
from memory_of_you.files.text_file import FileText, Skipped, read_file, split
from memory_of_you.telegram_export import Export
from memory_of_you.telegram_export.model import Message, MessageKind

if TYPE_CHECKING:
    # Annotations alone: importing a submodule of ingest here would run the
    # ingest package while this one is still loading, and the registry that
    # holds this source imports it back (SPEC-local-files.md, Task 10).
    from memory_of_you.ingest.settings import IngestSettings
    from memory_of_you.ingest.source import Reading

# A file's id is the first six bytes of its path's digest, so at most fifteen digits.
_ID_BYTES = 6


@dataclass(frozen=True, slots=True)
class Document:
    """A file, as the pipeline sees a conversation."""

    id: int
    path: str  # relative to the folder, "/" between names, in NFC
    kind: str  # text, pdf, docx or pptx

    @property
    def name(self) -> str:
        """What the pipeline reads where a conversation's name is: the file's path, which the header holds in the name's place."""
        return self.path


def file_id(path: str) -> int:
    """The first six bytes of the SHA-256 of the path in NFC, as an integer; stable under a touch and a copy, moved by a rename. The id of every conversation a file becomes, a folder's and a Telegram document's alike (carried 2027-01-01 from telegram-media, its Task 9)."""
    digest = sha256(unicodedata.normalize("NFC", path).encode("utf-8")).digest()
    return int.from_bytes(digest[:_ID_BYTES], "big")


def read_folder(folder: Path, settings: "IngestSettings") -> "Reading":
    """The folder's files as a reading: one conversation per file that gave text, its pieces numbered from one, each message without a time, its label the file's kind. A missing folder is `FILES_NOT_FOUND`, two names with one id `FILES_ID_CLASH`, and a folder holding more text than one run reads `FILES_TOO_LARGE`, all before anything is written."""
    # Imported here, so this module imports no ingest while the packages load:
    # the registry that holds this source imports this one back.
    from memory_of_you.ingest.source import Account, Characters, Reading

    if not folder.is_dir():
        raise MoyError(
            "FILES_NOT_FOUND",
            "The folder is missing, or is not a folder",
            "Point at the folder that holds the files",
        )
    skipped: dict[str, int] = {}
    documents: list[Document] = []
    file_texts: list[FileText] = []
    ids: dict[int, str] = {}
    messages: dict[int, tuple[Message, ...]] = {}
    total = 0
    for rel in _listed(folder, skipped):
        document, file_text = _read(rel, folder, settings, skipped)
        if document is None or file_text is None:
            continue
        if not file_text.text.strip():
            # A blank text is counted by the walk: the file gave no text.
            skipped["no text"] = skipped.get("no text", 0) + 1
            continue
        if document.id in ids:
            raise MoyError(
                "FILES_ID_CLASH",
                "Two files would share one id",
                "The id is the first bytes of the path's digest; nothing was written",
            )
        ids[document.id] = document.path
        documents.append(document)
        file_texts.append(file_text)
        messages[document.id] = tuple(
            Message(
                chat_id=document.id,
                id=number,
                at=None,
                kind=MessageKind.MESSAGE,
                sender_id=None,
                sender=document.kind,
                is_mine=None,
                text=piece,
                reply_to=None,
                edited_at=None,
                forwarded_from=None,
                media_type=None,
            )
            for number, piece in enumerate(split(file_text.text, settings), start=1)
        )
        total += len(file_text.text)
        if total > settings.files_max_total_bytes:
            raise MoyError(
                "FILES_TOO_LARGE",
                "The folder holds more text than one run reads",
                f"The text so far is {total} characters, and one run reads at most"
                f" {settings.files_max_total_bytes}",
            )
    account = Account(
        skipped=tuple(
            (reason, skipped[reason])
            for reason in SKIPPED_REASONS
            if skipped.get(reason)
        ),
        characters=Characters(
            placed=sum(text.characters.placed for text in file_texts),
            whitespace=sum(text.characters.whitespace for text in file_texts),
            separators=sum(text.characters.separators for text in file_texts),
        ),
        not_placed=_summed(text.not_placed for text in file_texts),
        parts_not_read=_summed(text.parts_not_read for text in file_texts),
        notes=sum(text.notes for text in file_texts),
    )
    export = Export.of(None, documents, messages)
    return Reading(
        export,
        account,
        (READER_VERSION, str(settings.files_max_bytes), settings.files_encoding or ""),
    )


def _listed(folder: Path, skipped: dict[str, int]) -> list[str]:
    """Every file's relative path below the folder, in sorted path order, with `/` between names, the path as the file system gave it. A hidden folder is counted and removed from the walk, so nothing below it is even listed; a symbolic link to a folder is counted and never entered; a folder that cannot be listed is counted through `walk`'s `onerror`, and the walk goes on."""
    files: list[str] = []

    def onerror(error: OSError) -> None:
        _count(skipped, "unreadable")

    for root, dirs, files_here in os.walk(
        folder, topdown=True, onerror=onerror, followlinks=False
    ):
        below = Path(root).relative_to(folder)
        rel_root = "" if below == Path(".") else below.as_posix()
        kept = []
        for name in dirs:
            if name.startswith("."):
                _count(skipped, "hidden")
                continue
            if (Path(root) / name).is_symlink():
                _count(skipped, "link")
                continue
            kept.append(name)
        dirs[:] = kept
        for name in files_here:
            files.append(f"{rel_root}/{name}" if rel_root else name)
    files.sort()
    return files


def _read(
    rel: str, folder: Path, settings: "IngestSettings", skipped: dict[str, int]
) -> tuple[Document | None, FileText | None]:
    """One entry, examined with `lstat` before anything is opened: a hidden name, a symbolic link, a file that is not regular, a name that breaks the header, a kind this build does not read and a file over the cap are counted and left where they lie; the rest is read by its kind, the bytes read once."""
    path = folder / Path(*rel.split("/"))
    if any(part.startswith(".") for part in rel.split("/")):
        _count(skipped, "hidden")
        return None, None
    try:
        info = os.lstat(path)
    except OSError:
        _count(skipped, "unreadable")
        return None, None
    if stat.S_ISLNK(info.st_mode):
        _count(skipped, "link")
        return None, None
    if not stat.S_ISREG(info.st_mode):
        # A pipe is never opened, which would wait for ever.
        _count(skipped, "not a regular file")
        return None, None
    if not _nameable(rel):
        _count(skipped, "name")
        return None, None
    kind = kind_of(rel)
    if kind is None:
        _count(skipped, "unknown kind")
        return None, None
    if info.st_size > settings.files_max_bytes:
        _count(skipped, "too large")
        return None, None
    document = Document(file_id(rel), unicodedata.normalize("NFC", rel), kind)
    try:
        return document, read_file(path, kind, settings)
    except Skipped as skipped_file:
        _count(skipped, skipped_file.reason)
    except OSError:
        # A file that cannot be read, or that disappeared between listing and
        # reading, is counted, and the walk goes on.
        _count(skipped, "unreadable")
    return None, None


def _nameable(path: str) -> bool:
    """Whether a relative path can be encoded in UTF-8 and is printable: a line break or a mark in a name would break the header."""
    try:
        path.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return path.isprintable()


def kind_of(path: str) -> str | None:
    """The kind the suffix names, in any case of letter; `None` when none does."""
    suffix = posixpath.splitext(path)[1].lower()
    for kind, suffixes in KINDS.items():
        if suffix in suffixes:
            return kind
    return None


def _count(skipped: dict[str, int], reason: str) -> None:
    skipped[reason] = skipped.get(reason, 0) + 1


def _summed(counts) -> tuple[tuple[str, int], ...]:
    """The (what, count) pairs of several files, summed by name and sorted."""
    total: dict[str, int] = {}
    for pairs in counts:
        for what, count in pairs:
            total[what] = total.get(what, 0) + count
    return tuple(sorted(total.items()))
