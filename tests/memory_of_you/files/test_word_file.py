"""The body part's walk (SPEC-local-files.md, Task 8, Behaviour 6): a Word file's paragraphs are its w:p elements in document order, nested ones included, and text the walk does not place is counted, never dropped in silence."""

import io
import zipfile

import pytest

from memory_of_you.files import read_file
from memory_of_you.files.text_file import Skipped
from memory_of_you.ingest.settings import IngestSettings

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
RELATIONSHIPS = "http://schemas.openxmlformats.org/package/2006/relationships"
OFFICE_DOCUMENT = (
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
)
CAP = 1_000_000
SETTINGS = IngestSettings()


def rels(pairs: list[tuple[str, str, str]]) -> str:
    """A rels file from (id, type, target) triples."""
    return (
        f'<?xml version="1.0"?><Relationships xmlns="{RELATIONSHIPS}">'
        + "".join(
            f'<Relationship Id="{rid}" Type="{kind}" Target="{target}"/>'
            for rid, kind, target in pairs
        )
        + "</Relationships>"
    )


def word(body: str, members: list[tuple[str, str]] | None = None) -> bytes:
    """A Word package whose main part holds `body`, with members beside it."""
    document = (
        f'<?xml version="1.0"?><w:document xmlns:w="{W}" xmlns:r="{R}"'
        f' xmlns:mc="{MC}">{body}</w:document>'
    )
    return package(
        [("_rels/.rels", rels([("rId1", OFFICE_DOCUMENT, "word/document.xml")]))]
        + [("word/document.xml", document)]
        + (members or [])
    )


def package(members: list[tuple[str, str]]) -> bytes:
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as bundle:
        for name, text in members:
            bundle.writestr(name, text)
    return archive.getvalue()


def read(body: str, members: list[tuple[str, str]] | None = None):
    """The Word package's FileText, read through read_file."""
    from memory_of_you.files import word_file

    return word_file.read_word(word(body, members), SETTINGS)


# ---- Abuse, first: markup compatibility is walked once ----


def test_an_alternate_content_element_is_walked_once_and_its_later_children_counted():
    body = (
        "<w:p><w:r><w:t>before</w:t></w:r>"
        "<mc:AlternateContent><mc:Choice><w:r><w:t>the newer form</w:t></w:r></mc:Choice>"
        "<mc:Fallback><w:r><w:t>the older one</w:t></w:r></mc:Fallback>"
        "</mc:AlternateContent></w:p>"
    )

    file_text = read(body)

    assert file_text.text == "beforethe newer form"
    assert file_text.not_placed == (("alternate copy", len("the older one")),)


# ---- The paragraphs, in document order ----


def test_paragraphs_are_the_w_p_elements_in_document_order():
    body = "<w:p><w:r><w:t>one</w:t></w:r></w:p><w:p><w:r><w:t>two</w:t></w:r></w:p>"

    assert read(body).text == "one\n\ntwo"


def test_an_empty_paragraph_is_a_paragraph_of_its_own():
    body = (
        "<w:p><w:r><w:t>one</w:t></w:r></w:p><w:p/><w:p><w:r><w:t>two</w:t></w:r></w:p>"
    )

    assert read(body).text == "one\n\n\n\ntwo"


def test_a_table_s_and_a_text_box_s_paragraphs_are_their_own():
    body = (
        "<w:p><w:r><w:t>before</w:t>"
        '<w:drawing><wp:inline xmlns:wp="urn:wp"><a:graphic xmlns:a="urn:a">'
        "<a:graphicData><w:txbxContent><w:p><w:r><w:t>in the box</w:t></w:r></w:p>"
        "</w:txbxContent></a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>"
        "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>in the cell</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
    )

    assert read(body).text == "before\n\nin the box\n\nin the cell"


def test_inserted_text_is_placed_and_every_w_t_in_document_order():
    body = (
        "<w:p><w:r><w:t>kept </w:t></w:r>"
        "<w:ins><w:r><w:t>inserted</w:t></w:r></w:ins></w:p>"
    )

    assert read(body).text == "kept inserted"


def test_a_tab_a_ptab_a_hyphen_and_breaks_inside_their_paragraph():
    body = (
        "<w:p><w:r><w:t>a</w:t><w:tab/><w:t>b</w:t><w:ptab/><w:t>c</w:t>"
        "<w:noBreakHyphen/><w:t>d</w:t><w:br/><w:t>e</w:t><w:cr/><w:t>f</w:t></w:r></w:p>"
    )

    assert read(body).text == "a\tb\tc-d\ne\nf"


def test_deleted_text_and_a_field_code_are_counted_never_placed():
    body = (
        "<w:p><w:r><w:t>kept</w:t></w:r>"
        "<w:del><w:r><w:delText>removed text</w:delText></w:r></w:del>"
        "<w:r><w:instrText> PAGE </w:instrText></w:r></w:p>"
    )

    file_text = read(body)

    assert file_text.text == "kept"
    assert file_text.not_placed == (
        ("deleted text", len("removed text")),
        ("field code", len(" PAGE ")),
    )


# ---- The parts not read, by name ----


def test_the_parts_not_read_are_counted_by_the_last_word_of_their_type():
    members = [
        ("word/header1.xml", "<w:hdr/>"),
        ("word/footer1.xml", "<w:ftr/>"),
        ("word/footnotes.xml", "<w:footnotes/>"),
        ("word/endnotes.xml", "<w:endnotes/>"),
        ("word/comments.xml", "<w:comments/>"),
        ("word/media/image1.png", "not text at all"),
    ]
    the_rels = rels(
        [
            ("rId1", OFFICE_DOCUMENT, "word/document.xml"),
            (
                "rId2",
                OFFICE_DOCUMENT[: OFFICE_DOCUMENT.rfind("/")] + "/header",
                "header1.xml",
            ),
            (
                "rId3",
                OFFICE_DOCUMENT[: OFFICE_DOCUMENT.rfind("/")] + "/footer",
                "footer1.xml",
            ),
            (
                "rId4",
                OFFICE_DOCUMENT[: OFFICE_DOCUMENT.rfind("/")] + "/footnotes",
                "footnotes.xml",
            ),
            (
                "rId5",
                OFFICE_DOCUMENT[: OFFICE_DOCUMENT.rfind("/")] + "/endnotes",
                "endnotes.xml",
            ),
            (
                "rId6",
                OFFICE_DOCUMENT[: OFFICE_DOCUMENT.rfind("/")] + "/comments",
                "comments.xml",
            ),
        ]
    )
    body = "<w:p><w:r><w:t>one</w:t></w:r></w:p>"

    file_text = read(body, [("word/_rels/document.xml.rels", the_rels), *members])

    assert file_text.parts_not_read == (
        ("comments", 1),
        ("endnotes", 1),
        ("footer", 1),
        ("footnotes", 1),
        ("header", 1),
        ("other", 1),
    )


def test_an_unrelated_member_is_other():
    body = "<w:p><w:r><w:t>one</w:t></w:r></w:p>"

    file_text = read(body, [("word/embeddings/object.bin", "data")])

    assert file_text.parts_not_read == (("other", 1),)


# ---- A lie in the namespace ----


def test_a_strict_document_is_unreadable_and_never_no_text():
    strict = (
        '<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/'
        'wordprocessingml/2006/strict"><w:p/></w:document>'
    )
    the_package = package(
        [
            ("_rels/.rels", rels([("rId1", OFFICE_DOCUMENT, "word/document.xml")])),
            ("word/document.xml", strict),
        ]
    )

    with pytest.raises(Skipped) as raised:
        read(the_package)

    assert raised.value.reason == "unreadable"


# ---- read_file serves docx ----


def test_read_file_serves_docx(tmp_path):
    path = tmp_path / "made.docx"
    path.write_bytes(word("<w:p><w:r><w:t>from the walk</w:t></w:r></w:p>"))

    file_text = read_file(path, "docx", SETTINGS)

    assert file_text.text == "from the walk"
    assert file_text.characters.placed == len("from the walk")
