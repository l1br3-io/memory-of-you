"""Premises 1 and 3 for the PDF reader, then the reader itself (SPEC-local-files.md, Task 6, Behaviours 5 and 11): pypdf reads a one-page PDF made by hand, is quiet outside a read, and the read runs over the bytes, under a fence that starts no program and shows no record."""

import ast
import logging
import subprocess
import sys
import warnings
import zipfile
from contextlib import contextmanager
from dataclasses import replace
from io import BytesIO
from pathlib import Path

import pytest
from pypdf import PdfReader
from pypdf.errors import LimitReachedError

import memory_of_you
from memory_of_you.files import Skipped, read_file
from memory_of_you.files.pdf_file import read_pdf
from memory_of_you.ingest.settings import IngestSettings

PAGE_TEXT = "Premise one"
MARKER = "the owner wrote something private"
PACKAGE = Path(memory_of_you.__file__).resolve().parent
READER = logging.getLogger("pypdf._reader")
SETTINGS = IngestSettings()


def pdf(*page_texts: str) -> bytes:
    """A PDF of as many pages as texts, each page with its text or none, made by hand: catalog, pages, a font, a content stream apiece, the xref offsets computed."""
    font_id = 3
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids ["
        + b" ".join(
            b"%d 0 R" % (font_id + 1 + 2 * index) for index in range(len(page_texts))
        )
        + b"] /Count %d >>" % len(page_texts),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for index, text in enumerate(page_texts):
        content = (
            b"" if text == "" else f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
        )
        page_id = font_id + 1 + 2 * index
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792]"
            b" /Resources << /Font << /F1 3 0 R >> >> /Contents %d 0 R >>"
            % (page_id + 1)
        )
        objects.append(
            b"<< /Length %d >>\nstream\n%s\nendstream" % (len(content), content)
        )
    return _assembled(objects)


def pdf_with_jbig2_stream() -> bytes:
    """A PDF whose page's content stream carries the JBIG2Decode filter, so reading its text would decode it."""
    content = b"BT /F1 12 Tf 72 720 Td (hello) Tj ET"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792]"
            b" /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>"
        ),
        b"<< /Length %d /Filter /JBIG2Decode >>\nstream\n%s\nendstream"
        % (len(content), content),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    return _assembled(objects)


def _assembled(objects: list[bytes]) -> bytes:
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref_at = len(out)
    out += b"xref\n0 %d\n" % (len(objects) + 1)
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref_at,
    )
    return bytes(out)


def one_page_pdf(text: str = PAGE_TEXT) -> bytes:
    """The smallest PDF pypdf takes, with one page of text."""
    return pdf(text)


# ---- Premise 1: pypdf reads a one-page PDF made by hand ----


@pytest.mark.parametrize("text", [PAGE_TEXT, "Book the train."])
def test_premise_pypdf_reads_a_one_page_pdf_made_by_hand(text):
    reader = PdfReader(BytesIO(one_page_pdf(text)))

    assert len(reader.pages) == 1
    assert reader.pages[0].extract_text(extraction_mode="plain") == text


# ---- Premise 3: pypdf is quiet outside a read ----

QUIET_CHILD = """
import logging, sys, warnings
records = []
counter = logging.Handler()
counter.emit = lambda record: records.append(record.getMessage())
root = logging.getLogger()
root.addHandler(counter)
root.setLevel(logging.DEBUG)
with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter("always")
    import pypdf
print(len(records), len(caught))
"""


def test_premise_pypdf_is_quiet_outside_a_read():
    result = subprocess.run(
        [sys.executable, "-I", "-c", QUIET_CHILD],
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout == "0 0\n"


# ---- Abuse, first: an encrypted PDF ----


def test_an_encrypted_pdf_is_encrypted_and_no_password_is_ever_passed(monkeypatch):
    calls = []

    class EncryptedReader:
        def __init__(self, *args, **kwargs):
            calls.append((args, kwargs))
            self.is_encrypted = True
            self.pages = ()

    monkeypatch.setattr("pypdf.PdfReader", EncryptedReader)

    with pytest.raises(Skipped) as raised:
        read_pdf(pdf("One."), SETTINGS)

    assert raised.value.reason == "encrypted"
    assert calls
    assert all("password" not in kwargs and len(args) == 1 for args, kwargs in calls)


# ---- The pages, joined with a blank line ----


def test_a_pdf_of_one_page_gives_its_text(tmp_path):
    path = tmp_path / "made.pdf"
    path.write_bytes(pdf("One."))

    assert read_file(path, "pdf", SETTINGS).text == "One."


def test_pages_are_joined_with_a_blank_line(tmp_path):
    path = tmp_path / "made.pdf"
    path.write_bytes(pdf("One.", "Two."))

    assert read_file(path, "pdf", SETTINGS).text == "One.\n\nTwo."


def test_a_page_that_gives_no_text_adds_nothing(tmp_path):
    path = tmp_path / "made.pdf"
    path.write_bytes(pdf("One.", "", "Two."))

    assert read_file(path, "pdf", SETTINGS).text == "One.\n\nTwo."


def test_the_cap_stops_the_read_at_a_page_s_end():
    settings = IngestSettings(files_max_bytes=10)

    with pytest.raises(Skipped) as raised:
        read_pdf(pdf("abc", "defghi"), settings)

    assert raised.value.reason == "too large"


def test_a_single_page_over_the_cap_is_too_large():
    settings = IngestSettings(files_max_bytes=20)

    with pytest.raises(Skipped) as raised:
        read_pdf(pdf("x" * 21), settings)

    assert raised.value.reason == "too large"


# ---- Whatever stops a page ends the file as unreadable ----


def test_a_pdf_holding_a_zip_is_unreadable_and_nothing_is_placed(tmp_path):
    path = tmp_path / "made.pdf"
    archive = BytesIO()
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("member.txt", "text")
    path.write_bytes(archive.getvalue())

    with pytest.raises(Skipped) as raised:
        read_file(path, "pdf", SETTINGS)

    assert raised.value.reason == "unreadable"


def test_a_jbig2_stream_makes_the_file_unreadable():
    with pytest.raises(Skipped) as raised:
        read_pdf(pdf_with_jbig2_stream(), SETTINGS)

    assert raised.value.reason == "unreadable"


def test_pypdf_s_own_limit_reached_error_is_unreadable_alike(monkeypatch):
    class LimitedReader:
        def __init__(self, *args, **kwargs):
            self.is_encrypted = False

        @property
        def pages(self):
            raise LimitReachedError("limit")

    monkeypatch.setattr("pypdf.PdfReader", LimitedReader)

    with pytest.raises(Skipped) as raised:
        read_pdf(pdf("One."), SETTINGS)

    assert raised.value.reason == "unreadable"


# ---- The fence: no program, and no record shown ----


def test_inside_the_fence_no_program_is_named_and_it_is_what_it_was_after(monkeypatch):
    import pypdf._configuration as configuration
    from pypdf._configuration import apply_configuration as real
    from pypdf._configuration import get_configuration

    seen = []

    @contextmanager
    def spy(**changes):
        with real(**changes):
            seen.append(get_configuration().jbig2dec_binary)
            yield

    monkeypatch.setattr(configuration, "apply_configuration", spy)
    # The configuration is frozen, so the named program is set by swapping the
    # context's current one, as pypdf itself does.
    named = replace(
        configuration.CURRENT_CONFIGURATION.get(),
        jbig2dec_binary="/usr/bin/jbig2dec",
    )
    token = configuration.CURRENT_CONFIGURATION.set(named)
    try:
        read_pdf(pdf("One."), SETTINGS)
        assert seen == [None]
        assert (
            configuration.CURRENT_CONFIGURATION.get().jbig2dec_binary
            == "/usr/bin/jbig2dec"
        )
    finally:
        configuration.CURRENT_CONFIGURATION.reset(token)


def test_a_record_and_a_warning_in_the_fence_are_counted_and_shown_never(
    monkeypatch, caplog, capsys
):
    class LoudReader:
        def __init__(self, *args, **kwargs):
            READER.warning("%s said it", MARKER)
            warnings.warn(f"a warning about {MARKER}")
            self.is_encrypted = False
            self.pages = ()

    monkeypatch.setattr("pypdf.PdfReader", LoudReader)
    heard: list[logging.LogRecord] = []
    sentinel = logging.Handler()
    sentinel.emit = lambda record: heard.append(record)
    root = logging.getLogger()
    root.addHandler(sentinel)
    try:
        file_text = read_pdf(pdf("One."), SETTINGS)
    finally:
        root.removeHandler(sentinel)

    assert file_text.notes == 2
    assert MARKER not in caplog.text
    assert MARKER not in capsys.readouterr().err
    assert heard == []


def test_the_fence_puts_the_logger_back():
    handlers, propagate, level = READER.handlers[:], READER.propagate, READER.level

    read_pdf(pdf("One."), SETTINGS)

    assert READER.handlers == handlers
    assert READER.propagate == propagate
    assert READER.level == level


# ---- pypdf is imported inside the read, nowhere else at import time ----


def test_no_pypdf_import_outside_a_function():
    # The module body alone: an import inside a function is the point.
    source = (PACKAGE / "files" / "pdf_file.py").read_text(encoding="utf-8")
    for node in ast.parse(source, filename="pdf_file.py").body:
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [] if node.level else [node.module or ""]
        else:
            continue
        assert not any(
            name == "pypdf" or name.startswith("pypdf.") for name in names
        ), names


def test_importing_the_module_loads_no_pypdf():
    child = (
        "import sys\n"
        "import memory_of_you.files.pdf_file\n"
        "loaded = [m for m in sys.modules if m == 'pypdf' or m.startswith('pypdf.')]\n"
        "print(loaded)\n"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-c", child],
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout == "[]\n"
