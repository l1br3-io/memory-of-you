"""A PowerPoint file: the slides' walk. The slides are the p:sldId elements of the presentation's list in that order, each found through its r:id, and a slide's paragraphs are its a:p elements in document order, a group's and a table cell's included."""

from memory_of_you.files.office_file import (
    PACKAGE_RELS,
    PRESENTATION_ROOT,
    SLIDE_ROOT,
    main_part,
    open_package,
    parts_not_read,
    read_member,
    rels_name,
    rels_of,
    resolve,
    walked,
)
from memory_of_you.files.text_file import FileText, Skipped, characters, split
from memory_of_you.ingest.settings import IngestSettings

# What holds text of its own in a PowerPoint package, named by the last word of
# its relationship's type (Behaviour 9).
TEXT_PARTS = ("notesSlide",)
# The attribute a p:sldId names its slide by.
R_ID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def read_slides(data: bytes, settings: IngestSettings) -> FileText:
    """A PowerPoint file read whole or not at all: its slides in the list's order, each part's root p:sld, every a:p a paragraph, an a:br a line break inside its paragraph, the parts not read by name."""
    cap = settings.files_max_bytes
    archive = open_package(data)
    name = main_part(archive, cap)
    rels = rels_of(archive, name, cap)
    paragraphs: list[str] = []
    not_placed: dict[str, int] = {}
    parsed = {name, PACKAGE_RELS, rels_name(name)}
    for slide_name in _slides(read_member(archive, name, cap), rels, name, cap):
        slide_paragraphs, slide_not_placed = _walked(
            read_member(archive, slide_name, cap), SLIDE_ROOT
        )
        parsed.add(slide_name)
        paragraphs.extend(slide_paragraphs)
        for what, count in slide_not_placed.items():
            not_placed[what] = not_placed.get(what, 0) + count
    joined = "\n\n".join(paragraphs)
    pieces = split(joined, settings)
    return FileText(
        joined,
        characters(joined, pieces),
        tuple(sorted(not_placed.items())),
        parts_not_read(archive, name, rels, parsed, TEXT_PARTS),
    )


def _slides(text: str, rels: dict, owner: str, cap: int) -> list[str]:
    """The slides the presentation's list names, in that order, each found through its r:id; one the rels do not hold, or name beyond the package, is `unreadable`."""
    slides: list[str] = []
    for event, element in walked(text, PRESENTATION_ROOT):
        if event == "start" and element.tag.rsplit("}", 1)[-1] == "sldId":
            relationship = rels.get(element.get(R_ID, ""))
            if relationship is None or relationship.external:
                raise Skipped("unreadable")
            slides.append(resolve(owner, relationship.target))
    return slides


def _walked(text: str, root: str) -> tuple[list[str], dict[str, int]]:
    """The paragraphs and the counts of one slide, over its events: a stack, never a recursion of ours. An AlternateContent element's first child alone is walked; each later one's text is counted as `alternate copy`."""
    # The buffers in their paragraphs' document order: one is appended when
    # its w:p or a:p begins, and filled until it ends.
    paragraphs: list[list[str]] = []
    buffers: list[list[str]] = []
    stack: list[tuple[str, bool, list[int] | None]] = []
    not_placed: dict[str, int] = {}
    for event, element in walked(text, root):
        local = element.tag.rsplit("}", 1)[-1]
        if event == "start":
            parent = stack[-1] if stack else None
            suppressed = parent is not None and parent[1]
            frame = None
            if parent is not None and parent[2] is not None:
                parent[2][0] += 1
                if parent[2][0] > 1:
                    suppressed = True
            if local == "AlternateContent":
                frame = [0]
            stack.append((local, suppressed, frame))
            if suppressed:
                continue
            if local == "p":
                # A paragraph of its own, nested ones included, in the order
                # it begins.
                buffer: list[str] = []
                paragraphs.append(buffer)
                buffers.append(buffer)
            if buffers and local == "br":
                buffers[-1].append("\n")
        else:
            local, suppressed, _ = stack.pop()
            if suppressed:
                not_placed["alternate copy"] = not_placed.get(
                    "alternate copy", 0
                ) + len(element.text or "")
            elif local == "t" and buffers:
                buffers[-1].append(element.text or "")
            elif local == "p" and buffers:
                buffers.pop()
    return ["".join(buffer) for buffer in paragraphs], not_placed
