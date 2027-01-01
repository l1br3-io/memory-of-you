"""Premises 2 and 4 for the Office reader, then the package it reads (SPEC-local-files.md, Task 7, Behaviour 10): a `str` beginning with an XML declaration parses with ElementTree, a package written by `zipfile` in a test opens as a package, and the main part is found by its relationship, each member checked before it is read, a document type definition refused before any parse."""

import io
import zipfile
from types import SimpleNamespace
from xml.etree import ElementTree

import pytest

from memory_of_you.files.office_file import (
    DOCUMENT_ROOT,
    main_part,
    open_package,
    read_main_part,
    read_member,
    rels_of,
    resolve,
)
from memory_of_you.files.text_file import Skipped

CAP = 1_000_000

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


# ---- The package (Task 7) ----

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
RELATIONSHIPS = "http://schemas.openxmlformats.org/package/2006/relationships"
OFFICE_DOCUMENT = (
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
)

RELS = (
    f'<?xml version="1.0" ?><Relationships xmlns="{RELATIONSHIPS}">'
    f'<Relationship Id="rId1" Type="{OFFICE_DOCUMENT}" Target="word/document.xml"/>'
    "</Relationships>"
)
DOCUMENT = f'<?xml version="1.0"?><w:document xmlns:w="{W}"/>'


def package(members: list[tuple[str, str]]) -> bytes:
    """A package written by `zipfile`, as one Word or PowerPoint wrote."""
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as bundle:
        for name, text in members:
            bundle.writestr(name, text)
    return archive.getvalue()


def a_document(members: list[tuple[str, str]] | None = None) -> bytes:
    """The smallest Word package: the package's relationships naming the main part, and the main part with its root."""
    return package(
        [("_rels/.rels", RELS), ("word/document.xml", DOCUMENT)] + (members or [])
    )


# ---- Abuse, first: a document type definition ----


def test_a_document_type_definition_is_refused_before_any_parse():
    billion = (
        '<?xml version="1.0"?><!DOCTYPE w:document ['
        '<!ENTITY a "the sentinel in its entity">'
        '<!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">'
        f']><w:document xmlns:w="{W}">&b;</w:document>'
    )

    with pytest.raises(Skipped) as raised:
        read_main_part(
            open_package(
                package([("_rels/.rels", RELS), ("word/document.xml", billion)])
            ),
            CAP,
            DOCUMENT_ROOT,
        )

    assert raised.value.reason == "unreadable"
    assert str(raised.value) == "unreadable"
    assert "the sentinel in its entity" not in str(raised.value)


# ---- The main part, by its relationship ----


def test_the_main_part_is_the_target_of_the_office_document_relationship():
    archive = open_package(a_document())

    assert main_part(archive, CAP) == "word/document.xml"


def test_an_absolute_target_is_taken_from_the_package_root():
    rels = RELS.replace('Target="word/document.xml"', 'Target="/word/document.xml"')

    archive = open_package(
        package([("_rels/.rels", rels), ("word/document.xml", DOCUMENT)])
    )

    assert main_part(archive, CAP) == "word/document.xml"


def test_no_office_document_relationship_is_unreadable():
    rels = (
        f'<?xml version="1.0" ?><Relationships xmlns="{RELATIONSHIPS}">'
        f'<Relationship Id="rId1" Type="{OFFICE_DOCUMENT[: OFFICE_DOCUMENT.rfind("/")]}/extended-properties" Target="docProps/core.xml"/>'
        "</Relationships>"
    )

    archive = open_package(package([("_rels/.rels", rels)]))

    with pytest.raises(Skipped) as raised:
        main_part(archive, CAP)

    assert raised.value.reason == "unreadable"


# ---- Relationships beside their part ----


def test_a_part_s_relationships_are_in_a_rels_file_beside_it():
    slide_rels = (
        f'<?xml version="1.0" ?><Relationships xmlns="{RELATIONSHIPS}">'
        f'<Relationship Id="rId2" Type="{OFFICE_DOCUMENT[: OFFICE_DOCUMENT.rfind("/")]}/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>'
        "</Relationships>"
    )
    archive = open_package(
        package(
            [
                ("_rels/.rels", RELS),
                ("word/document.xml", DOCUMENT),
                ("ppt/slides/_rels/slide1.xml.rels", slide_rels),
            ]
        )
    )

    found = rels_of(archive, "ppt/slides/slide1.xml", CAP)

    assert found["rId2"].target == "../slideLayouts/slideLayout1.xml"
    assert found["rId2"].external is False


def test_a_relationship_with_an_external_target_is_never_followed():
    rels = (
        f'<?xml version="1.0" ?><Relationships xmlns="{RELATIONSHIPS}">'
        f'<Relationship Id="rId1" Type="{OFFICE_DOCUMENT}" Target="https://elsewhere.example/doc.xml"'
        ' TargetMode="External"/>'
        "</Relationships>"
    )
    archive = open_package(package([("_rels/.rels", rels)]))

    assert rels_of(archive, "", CAP)["rId1"].external is True
    with pytest.raises(Skipped) as raised:
        main_part(archive, CAP)

    assert raised.value.reason == "unreadable"


def test_resolve_takes_a_relative_target_against_the_owner_s_folder():
    assert resolve("word/document.xml", "media/image1.png") == "word/media/image1.png"
    assert resolve("", "word/document.xml") == "word/document.xml"
    assert resolve("word/document.xml", "/ppt/media/pic.png") == "ppt/media/pic.png"
    assert (
        resolve("ppt/slides/slide1.xml", "../slideLayouts/slideLayout1.xml")
        == "ppt/slideLayouts/slideLayout1.xml"
    )


# ---- A member, checked before it is read ----


def test_the_main_part_s_root_must_be_the_format_s():
    other = f'<?xml version="1.0"?><w:stuff xmlns:w="{W}"/>'
    archive = open_package(
        package([("_rels/.rels", RELS), ("word/document.xml", other)])
    )

    with pytest.raises(Skipped) as raised:
        read_main_part(archive, CAP, DOCUMENT_ROOT)

    assert raised.value.reason == "unreadable"


def test_a_member_over_the_cap_is_too_large_and_is_not_read():
    big = DOCUMENT + "<!-- " + "x" * 2000 + " -->"
    archive = open_package(package([("_rels/.rels", RELS), ("word/document.xml", big)]))

    with pytest.raises(Skipped) as raised:
        read_member(archive, "word/document.xml", 1000)

    assert raised.value.reason == "too large"


def test_a_member_that_does_not_decode_as_utf_8_is_unreadable():
    archive = open_package(
        package(
            [
                ("_rels/.rels", RELS),
                # Raw bytes, so no codec quietly names them: é as latin-1's one byte.
                ("word/document.xml", DOCUMENT.encode() + b"caf\xe9"),
            ]
        )
    )

    with pytest.raises(Skipped) as raised:
        read_member(archive, "word/document.xml", CAP)

    assert raised.value.reason == "unreadable"


def test_a_member_that_is_not_xml_is_unreadable():
    archive = open_package(
        package([("_rels/.rels", RELS), ("word/document.xml", "just text")])
    )

    with pytest.raises(Skipped) as raised:
        read_main_part(archive, CAP, DOCUMENT_ROOT)

    assert raised.value.reason == "unreadable"


class LyingArchive:
    """An archive whose stream gives more than its declared size."""

    def getinfo(self, name):
        return SimpleNamespace(file_size=10)

    def open(self, name):
        return io.BytesIO(b"x" * 100)


def test_an_archive_whose_stream_gives_more_than_it_declared_is_stopped_at_the_cap():
    with pytest.raises(Skipped) as raised:
        read_member(LyingArchive(), "word/document.xml", 20)

    assert raised.value.reason == "too large"


def test_anything_that_is_not_a_package_is_unreadable():
    with pytest.raises(Skipped) as raised:
        open_package(b"PK\x03\x04 not a zip after all")

    assert raised.value.reason == "unreadable"
