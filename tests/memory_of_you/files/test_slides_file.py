"""The slides' walk (SPEC-local-files.md, Task 8, Behaviour 7): the slides are the p:sldId elements of the presentation's list in that order, each found through its r:id, and a slide's paragraphs are its a:p elements in document order."""

import io
import zipfile

import pytest

from memory_of_you.files import read_file
from memory_of_you.files.text_file import Skipped
from memory_of_you.ingest.settings import IngestSettings

A = "http://schemas.openxmlformats.org/drawingml/2006/main"
P = "http://schemas.openxmlformats.org/presentationml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
RELATIONSHIPS = "http://schemas.openxmlformats.org/package/2006/relationships"
OFFICE_DOCUMENT = (
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
)
BASE = OFFICE_DOCUMENT[: OFFICE_DOCUMENT.rfind("/")]
SETTINGS = IngestSettings()


def rels(pairs: list[tuple[str, str, str]]) -> str:
    return (
        f'<?xml version="1.0"?><Relationships xmlns="{RELATIONSHIPS}">'
        + "".join(
            f'<Relationship Id="{rid}" Type="{kind}" Target="{target}"/>'
            for rid, kind, target in pairs
        )
        + "</Relationships>"
    )


def slide(body: str) -> str:
    return f'<?xml version="1.0"?><p:sld xmlns:p="{P}" xmlns:a="{A}">{body}</p:sld>'


def one_slide(body: str, slide_rels: list[tuple[str, str, str]] | None = None) -> bytes:
    """A PowerPoint package of one slide, written in the order its members stand here."""
    the_rels = [("rId2", BASE + "/slide", "slides/slide1.xml"), *(slide_rels or [])]
    listing = '<p:sldId id="256" r:id="rId2"/>'
    the_presentation = (
        f'<?xml version="1.0"?><p:presentation xmlns:p="{P}" xmlns:r="{R}">'
        f"<p:sldIdLst>{listing}</p:sldIdLst></p:presentation>"
    )
    return package(
        [
            ("_rels/.rels", rels([("rId1", OFFICE_DOCUMENT, "ppt/presentation.xml")])),
            ("ppt/presentation.xml", the_presentation),
            ("ppt/_rels/presentation.xml.rels", rels(the_rels)),
            ("ppt/slides/slide1.xml", slide(body)),
        ]
    )


def package(members: list[tuple[str, str]]) -> bytes:
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as bundle:
        for name, text in members:
            bundle.writestr(name, text)
    return archive.getvalue()


def _read_slides(the_package: bytes):
    from memory_of_you.files import slides_file

    return slides_file.read_slides(the_package, SETTINGS)


def read(slide_ids: list[str], slide_rels: list[tuple[str, str, str]]):
    """A package of two named slides and no parts beside them, read: whatever it raises is the test's."""
    listing = "".join(
        f'<p:sldId id="{256 + index}" r:id="{rid}"/>'
        for index, rid in enumerate(slide_ids)
    )
    the_presentation = (
        f'<?xml version="1.0"?><p:presentation xmlns:p="{P}" xmlns:r="{R}">'
        f"<p:sldIdLst>{listing}</p:sldIdLst></p:presentation>"
    )
    the_package = package(
        [
            ("_rels/.rels", rels([("rId1", OFFICE_DOCUMENT, "ppt/presentation.xml")])),
            ("ppt/presentation.xml", the_presentation),
            ("ppt/_rels/presentation.xml.rels", rels(slide_rels)),
        ]
    )
    return _read_slides(the_package)


# ---- Abuse, first: a slide that is missing ----


def test_a_slide_the_list_names_but_the_rels_do_not_hold_is_unreadable():
    with pytest.raises(Skipped) as raised:
        read(["rId2", "rId9"], [("rId2", BASE + "/slide", "slides/slide1.xml")])

    assert raised.value.reason == "unreadable"


def test_a_slide_part_missing_from_the_archive_is_unreadable():
    with pytest.raises(Skipped) as raised:
        read(["rId2"], [("rId2", BASE + "/slide", "slides/slide1.xml")])

    assert raised.value.reason == "unreadable"


def test_a_slide_whose_root_is_not_p_sld_is_unreadable():
    the_package = package(
        [
            ("_rels/.rels", rels([("rId1", OFFICE_DOCUMENT, "ppt/presentation.xml")])),
            (
                "ppt/presentation.xml",
                (
                    f'<?xml version="1.0"?><p:presentation xmlns:p="{P}" xmlns:r="{R}">'
                    '<p:sldIdLst><p:sldId id="256" r:id="rId2"/></p:sldIdLst>'
                    "</p:presentation>"
                ),
            ),
            (
                "ppt/_rels/presentation.xml.rels",
                rels([("rId2", BASE + "/slide", "slides/slide1.xml")]),
            ),
            ("ppt/slides/slide1.xml", f'<?xml version="1.0"?><a:thing xmlns:a="{A}"/>'),
        ]
    )

    from memory_of_you.files import slides_file

    with pytest.raises(Skipped) as raised:
        slides_file.read_slides(the_package, SETTINGS)

    assert raised.value.reason == "unreadable"


# ---- The order of the list, which is not the order of the members ----


def test_the_slides_are_walked_in_the_list_s_order():
    # slide2 stands in the archive before slide1, and the list still names
    # slide1 first.
    the_package = package(
        [
            ("_rels/.rels", rels([("rId1", OFFICE_DOCUMENT, "ppt/presentation.xml")])),
            (
                "ppt/presentation.xml",
                (
                    f'<?xml version="1.0"?><p:presentation xmlns:p="{P}" xmlns:r="{R}">'
                    '<p:sldIdLst><p:sldId id="256" r:id="rId2"/>'
                    '<p:sldId id="257" r:id="rId7"/></p:sldIdLst>'
                    "</p:presentation>"
                ),
            ),
            (
                "ppt/_rels/presentation.xml.rels",
                rels(
                    [
                        ("rId2", BASE + "/slide", "slides/slide1.xml"),
                        ("rId7", BASE + "/slide", "slides/slide2.xml"),
                    ]
                ),
            ),
            (
                "ppt/slides/slide2.xml",
                slide(
                    "<p:cSld><p:spTree><a:p><a:r><a:t>from second</a:t></a:r></a:p></p:spTree></p:cSld>"
                ),
            ),
            (
                "ppt/slides/slide1.xml",
                slide(
                    "<p:cSld><p:spTree><a:p><a:r><a:t>from first</a:t></a:r></a:p></p:spTree></p:cSld>"
                ),
            ),
        ]
    )

    from memory_of_you.files import slides_file

    file_text = slides_file.read_slides(the_package, SETTINGS)

    assert file_text.text == "from first\n\nfrom second"


# ---- The paragraphs of a slide ----


def test_a_group_s_and_a_table_s_paragraphs_and_a_break():
    body = (
        "<p:cSld><p:spTree>"
        "<p:grpSp><p:sp><p:txBody><a:p><a:r><a:t>in the group</a:t></a:r></a:p>"
        "</p:txBody></p:sp></p:grpSp>"
        "<a:tbl><a:tr><a:tc><a:p><a:r><a:t>in the cell</a:t></a:r>"
        "<a:br/><a:r><a:t>after the break</a:t></a:r></a:p></a:tc></a:tr></a:tbl>"
        "</p:spTree></p:cSld>"
    )

    from memory_of_you.files import slides_file

    file_text = slides_file.read_slides(one_slide(body), SETTINGS)

    assert file_text.text == "in the group\n\nin the cell\nafter the break"


def test_notes_are_counted_never_read():
    body = "<p:cSld><p:spTree><a:p><a:r><a:t>on the slide</a:t></a:r></a:p></p:spTree></p:cSld>"
    notes = (
        "<p:cSld><p:spTree><a:p><a:r><a:t>the marker in its notes</a:t></a:r></a:p>"
        "</p:spTree></p:cSld>"
    )
    the_package = package(
        [
            ("_rels/.rels", rels([("rId1", OFFICE_DOCUMENT, "ppt/presentation.xml")])),
            (
                "ppt/presentation.xml",
                (
                    f'<?xml version="1.0"?><p:presentation xmlns:p="{P}" xmlns:r="{R}">'
                    '<p:sldIdLst><p:sldId id="256" r:id="rId2"/></p:sldIdLst>'
                    "</p:presentation>"
                ),
            ),
            (
                "ppt/_rels/presentation.xml.rels",
                rels(
                    [
                        ("rId2", BASE + "/slide", "slides/slide1.xml"),
                        ("rId3", BASE + "/notesSlide", "notesSlides/notesSlide1.xml"),
                    ]
                ),
            ),
            ("ppt/slides/slide1.xml", slide(body)),
            ("ppt/notesSlides/notesSlide1.xml", slide(notes)),
        ]
    )

    from memory_of_you.files import slides_file

    file_text = slides_file.read_slides(the_package, SETTINGS)

    assert file_text.text == "on the slide"
    assert "the marker in its notes" not in file_text.text
    assert file_text.parts_not_read == (("notesSlide", 1),)


def test_an_unrelated_member_is_other():
    body = "<p:cSld><p:spTree><a:p><a:r><a:t>on the slide</a:t></a:r></a:p></p:spTree></p:cSld>"
    the_package = package(
        [
            ("_rels/.rels", rels([("rId1", OFFICE_DOCUMENT, "ppt/presentation.xml")])),
            (
                "ppt/presentation.xml",
                (
                    f'<?xml version="1.0"?><p:presentation xmlns:p="{P}" xmlns:r="{R}">'
                    '<p:sldIdLst><p:sldId id="256" r:id="rId2"/></p:sldIdLst>'
                    "</p:presentation>"
                ),
            ),
            (
                "ppt/_rels/presentation.xml.rels",
                rels([("rId2", BASE + "/slide", "slides/slide1.xml")]),
            ),
            ("ppt/slides/slide1.xml", slide(body)),
            ("ppt/media/image1.png", "data"),
        ]
    )

    from memory_of_you.files import slides_file

    file_text = slides_file.read_slides(the_package, SETTINGS)

    assert file_text.parts_not_read == (("other", 1),)


# ---- read_file serves pptx ----


def test_read_file_serves_pptx(tmp_path):
    path = tmp_path / "made.pptx"
    path.write_bytes(
        one_slide(
            "<p:cSld><p:spTree><a:p><a:r><a:t>from the walk</a:t></a:r></a:p></p:spTree></p:cSld>"
        )
    )

    file_text = read_file(path, "pptx", SETTINGS)

    assert file_text.text == "from the walk"
