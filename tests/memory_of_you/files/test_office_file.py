"""Premises 2 and 4 for the Office reader (SPEC-local-files.md, Testing strategy): a `str` beginning with an XML declaration parses with ElementTree, and a package written by `zipfile` in a test opens as a package. No reader exists yet; these facts are proven before anything is built on them."""

import zipfile
from xml.etree import ElementTree

MEMBERS = [
    (
        "[Content_Types].xml",
        b'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>',
    ),
    ("word/document.xml", b'<w:document xmlns:w="urn:test"/>'),
]

DOCUMENT_TEXT = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<w:document xmlns:w="urn:test"/>'
)


# ---- Premise 2: a `str` that begins with an XML declaration parses ----


def test_premise_a_str_beginning_with_an_xml_declaration_parses():
    root = ElementTree.fromstring(DOCUMENT_TEXT)

    assert root.tag == "{urn:test}document"


# ---- Premise 4: a package written by `zipfile` opens as a package ----


def test_premise_a_package_written_by_zipfile_opens_as_a_package(tmp_path):
    package = tmp_path / "made.docx"
    with zipfile.ZipFile(package, "w") as archive:
        for name, data in MEMBERS:
            archive.writestr(name, data)

    with zipfile.ZipFile(package) as archive:
        assert archive.namelist() == [name for name, _ in MEMBERS]
        for info in archive.infolist():
            declared = next(data for name, data in MEMBERS if name == info.filename)
            assert info.file_size == len(declared)
            assert archive.read(info.filename) == declared
