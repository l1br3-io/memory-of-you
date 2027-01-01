"""A text file: its bytes name its encoding, decoding is strict, and every character of the decoded text is placed in a piece, counted as a separator, or counted as whitespace."""

import codecs
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    # Annotations alone: see folder.py for why this is not a module import.
    from memory_of_you.ingest.settings import IngestSettings
    from memory_of_you.ingest.source import Characters

# The line breaks `_one_line` reads back, and the cut looks for.
BREAK = re.compile(r"\r\n|\n|\r")
# A sentence end: punctuation, then a whitespace character.
SENTENCE_ENDS = (".", "!", "?")
_TEXT_KIND = "text"


@dataclass(frozen=True, slots=True)
class FileText:
    """What one file gave, before it is cut into messages: its text, and every character of that text accounted for."""

    text: str  # a text file's decoded text; a document's paragraphs, a blank line between two
    characters: "Characters"
    not_placed: tuple[tuple[str, int], ...] = ()  # (what, characters)
    parts_not_read: tuple[tuple[str, int], ...] = ()  # (what, parts)
    notes: int = 0


class Skipped(Exception):
    """A file this build does not read, and why: `reason` is one of SKIPPED_REASONS, and nothing else travels with it."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def read_file(path: Path, kind: str, settings: "IngestSettings") -> FileText:
    """One file of a named kind, read whole or not at all: its text, with every character accounted for. Whatever stops it raises `Skipped`, outside the block that caught a library's error, so no name, no text and no exception travel with it. The bytes are read once, here."""
    if kind == _TEXT_KIND:
        return _read_text(path.read_bytes(), settings)
    if kind == "pdf":
        # Imported here, so a server that never reads a file never loads pypdf.
        from memory_of_you.files import pdf_file

        return pdf_file.read_pdf(path.read_bytes(), settings)
    if kind == "docx":
        from memory_of_you.files import word_file

        return word_file.read_word(path.read_bytes(), settings)
    if kind == "pptx":
        from memory_of_you.files import slides_file

        return slides_file.read_slides(path.read_bytes(), settings)
    raise Skipped("unknown kind")


def _read_text(data: bytes, settings: "IngestSettings") -> FileText:
    """A text file's bytes as a `FileText`; `undecodable` when no codec names them, `too large` past the cap of characters."""
    text = _decode(data, settings.files_encoding)
    # Raised outside any except block, so nothing of the failure travels with it.
    if text is None:
        raise Skipped("undecodable")
    if len(text) > settings.files_max_bytes:
        raise Skipped("too large")
    pieces = split(text, settings)
    return FileText(text, characters(text, pieces))


def _decode(data: bytes, fallback: str | None) -> str | None:
    """The decoded text, or `None` when the bytes are `undecodable`: a UTF-32 mark, in either byte order, is looked for first, since one of them begins with the UTF-16 mark; a UTF-16 mark reads as `utf-16`; a UTF-8 mark as `utf-8-sig`; under a mark a decoding error is final; anything else reads as `utf-8` and, on a decoding error, once more as the owner's encoding when it is set. Decoding is strict, nothing is replaced, and no text file holds a NUL character."""
    if data.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        return None
    under_a_mark = False
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        encoding, under_a_mark = "utf-16", True
    elif data.startswith(codecs.BOM_UTF8):
        encoding, under_a_mark = "utf-8-sig", True
    else:
        encoding = "utf-8"
    try:
        text = data.decode(encoding, "strict")
    except UnicodeDecodeError:
        if under_a_mark or fallback is None:
            return None
        try:
            text = data.decode(fallback, "strict")
        except (UnicodeDecodeError, LookupError):
            return None
    return None if "\x00" in text else text


def split(text: str, settings: "IngestSettings") -> tuple[str, ...]:
    """The pieces: every paragraph of `text`, stripped, and a long one cut from its start into pieces of at most half the episode's characters. The pieces keep their inner whitespace and line breaks."""
    cap = settings.episode_max_chars // 2
    pieces: list[str] = []
    for paragraph in _paragraphs(text):
        pieces.extend(_cut(paragraph, cap) if len(paragraph) > cap else (paragraph,))
    return tuple(pieces)


def characters(text: str, pieces: tuple[str, ...]) -> "Characters":
    """Every character of `text` counted once: placed in a piece's text, its line breaks aside; a separator, every line-break character, wherever it sits; or whitespace, the rest. The three add up to the length of the text."""
    # Imported here, so this module imports no ingest while the packages load:
    # the registry that holds the files source imports this package back.
    from memory_of_you.ingest.source import Characters

    separators = sum(len(found) for found in BREAK.findall(text))
    in_pieces = sum(len(piece) for piece in pieces)
    breaks_in_pieces = sum(
        len(found) for piece in pieces for found in BREAK.findall(piece)
    )
    placed = in_pieces - breaks_in_pieces
    return Characters(placed, len(text) - placed - separators, separators)


def _paragraphs(text: str) -> list[str]:
    """Each run of lines with no blank line in it, its line breaks kept, stripped of the whitespace at its two ends. A line is blank when it is empty or whitespace alone."""
    paragraphs: list[str] = []
    current: list[str] = []
    for index, token in enumerate(_SPLIT.split(text)):
        if index % 2:
            # A line break: part of the paragraph in progress, which keeps it.
            if current:
                current.append(token)
        elif token == "" or token.isspace():
            # A blank line ends the paragraph in progress.
            if current:
                paragraphs.append("".join(current).strip())
                current = []
        else:
            current.append(token)
    if current:
        paragraphs.append("".join(current).strip())
    return paragraphs


# With the break captured, `split` alternates line, break, line, ... .
_SPLIT = re.compile(r"(\r\n|\n|\r)")


def _cut(paragraph: str, cap: int) -> tuple[str, ...]:
    """A long paragraph cut from its start into pieces of at most `cap` characters: a piece ends at the last sentence end that leaves it at least half the cap, else at the last whitespace before the cap, else exactly at the cap; the whitespace character at a cut is not placed."""
    pieces: list[str] = []
    rest = paragraph
    while len(rest) > cap:
        end, dropped = _cut_at(rest, cap)
        pieces.append(rest[:end])
        rest = rest[end + dropped :]
    pieces.append(rest)
    return tuple(pieces)


def _cut_at(rest: str, cap: int) -> tuple[int, int]:
    """Where the piece in progress ends, and how many whitespace characters the cut drops."""
    for end in range(cap, cap // 2 - 1, -1):
        # A sentence end just before a whitespace character.
        if rest[end - 1] in SENTENCE_ENDS and rest[end].isspace():
            return end, 1
    for end in range(cap, 0, -1):
        if rest[end].isspace():
            return end, 1
    return cap, 0
