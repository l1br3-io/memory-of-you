"""The readers that turn a file of the owner's own into text: the rule every kind goes through, and one reader per kind. The walk that serves a folder is `folder.py` (SPEC-local-files.md, Project structure)."""

# Raised by hand whenever a reader, a suffix list or the paragraph rule changes
# what it places; in the fingerprint, so a journal never holds as done the
# episodes of a text no reader gives any more.
READER_VERSION = "1"

# Why a file is never read, in the order the account shows them.
SKIPPED_REASONS = (
    "hidden",
    "link",
    "not a regular file",
    "name",
    "unknown kind",
    "undecodable",
    "too large",
    "encrypted",
    "unreadable",
    "no text",
)

# The suffix names the kind (decision 3), in any case of letter. These stand
# before the imports below, whose modules read them back from this package.
TEXT_SUFFIXES = (".txt", ".md", ".markdown", ".rst", ".org", ".adoc", ".tex")
PDF_SUFFIXES = (".pdf",)
WORD_SUFFIXES = (".docx",)
SLIDES_SUFFIXES = (".pptx",)
KINDS = {
    "text": TEXT_SUFFIXES,
    "pdf": PDF_SUFFIXES,
    "docx": WORD_SUFFIXES,
    "pptx": SLIDES_SUFFIXES,
}

from memory_of_you.files.folder import Document, read_folder
from memory_of_you.files.text_file import FileText, Skipped, read_file
from memory_of_you.ingest.source import Characters

__all__ = [
    "KINDS",
    "PDF_SUFFIXES",
    "READER_VERSION",
    "SKIPPED_REASONS",
    "SLIDES_SUFFIXES",
    "TEXT_SUFFIXES",
    "WORD_SUFFIXES",
    "Characters",
    "Document",
    "FileText",
    "Skipped",
    "read_file",
    "read_folder",
]
