"""Premises 1 and 3 for the PDF reader (SPEC-local-files.md, Testing strategy): a one-page PDF made by hand is read by pypdf, and pypdf is quiet outside a read. No reader exists yet; these facts are proven before anything is built on them."""

import subprocess
import sys
from io import BytesIO

import pytest
from pypdf import PdfReader

PAGE_TEXT = "Premise one"


def one_page_pdf(text: str = PAGE_TEXT) -> bytes:
    """The smallest PDF pypdf takes: catalog, pages, one page, a font, a content stream, with the xref offsets computed as the format asks."""
    content = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792]"
            b" /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>"
        ),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(content), content),
    ]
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
