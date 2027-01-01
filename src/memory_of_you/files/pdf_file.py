"""A PDF, read with pypdf over the bytes and inside its fence: no program is ever started, and every record and warning of the reader is counted and shown never. One page is all that is ever held beyond the cap."""

import logging
import warnings
from collections.abc import Iterator
from contextlib import contextmanager

from memory_of_you.files.text_file import FileText, Skipped, characters, split
from memory_of_you.ingest.settings import IngestSettings

# The reader talks here; its children's records reach it when they propagate.
READER = logging.getLogger("pypdf")


class _Counter(logging.Handler):
    """A handler that counts, and formats nothing."""

    def __init__(self, notes: list[int]) -> None:
        super().__init__()
        self._notes = notes

    def emit(self, record: logging.LogRecord) -> None:
        self._notes[0] += 1


@contextmanager
def counted(notes: list[int]) -> Iterator[None]:
    """Count every record of the `pypdf` logger and its children, and every warning raised in the block; format none. The logger's handlers, its propagate and its level are put back on exit."""
    counter = _Counter(notes)
    propagate, level = READER.propagate, READER.level
    READER.addHandler(counter)
    READER.propagate = False
    READER.setLevel(logging.DEBUG)
    caught = warnings.catch_warnings(record=True)
    recorded = caught.__enter__()
    warnings.simplefilter("always")
    try:
        yield
    finally:
        notes[0] += len(recorded)
        caught.__exit__(None, None, None)
        READER.removeHandler(counter)
        READER.propagate = propagate
        READER.setLevel(level)


def read_pdf(data: bytes, settings: IngestSettings) -> FileText:
    """A PDF read whole or not at all: every page's text in the plain mode, joined with a blank line, every character accounted for, and the reader's notes counted and shown never. Whatever a page or the reader raises ends the file as `unreadable`, pypdf's own limits alike."""
    notes: list[int] = [0]
    text = None
    failure = None
    with counted(notes), _no_program():
        # pypdf is imported here and nowhere else at import time, so the page's
        # server, which never reads a file, never loads it.
        from io import BytesIO

        from pypdf import PdfReader

        try:
            reader = PdfReader(BytesIO(data))
            if reader.is_encrypted:
                raise Skipped("encrypted")
            pages: list[str] = []
            for page in reader.pages:
                page_text = page.extract_text(extraction_mode="plain")
                if page_text:
                    pages.append(page_text)
                    if len("\n\n".join(pages)) > settings.files_max_bytes:
                        raise Skipped("too large")
            text = "\n\n".join(pages)
        except Skipped as skipped:
            failure = skipped.reason
        except Exception:  # noqa: BLE001
            failure = "unreadable"
    # Raised outside the except block, so no exception of the library's is
    # chained to ours and its text travels nowhere.
    if text is None:
        raise Skipped(failure)
    pieces = split(text, settings)
    return FileText(text, characters(text, pieces), notes=notes[0])


def _no_program():
    """pypdf's configuration with no program to call, for the block only."""
    from pypdf._configuration import apply_configuration

    return apply_configuration(jbig2dec_binary=None)
