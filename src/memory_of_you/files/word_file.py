"""A Word file: the body part's walk. Its paragraphs are the w:p elements in document order, nested ones included, and text the walk does not place is counted, never dropped in silence."""

from memory_of_you.files.office_file import (
    DOCUMENT_ROOT,
    PACKAGE_RELS,
    main_part,
    open_package,
    parts_not_read,
    read_member,
    rels_name,
    rels_of,
    walked,
)
from memory_of_you.files.text_file import FileText, characters, split
from memory_of_you.ingest.settings import IngestSettings

# What holds text of its own in a Word package, named by the last word of its
# relationship's type (Behaviour 9).
TEXT_PARTS = ("header", "footer", "footnotes", "endnotes", "comments")


def read_word(data: bytes, settings: IngestSettings) -> FileText:
    """A Word file read whole or not at all: every w:p a paragraph, nested ones included, a tab, a hyphen and a break placed, deleted text and a field code counted, an AlternateContent element walked once and its later children counted, the parts not read by name."""
    cap = settings.files_max_bytes
    archive = open_package(data)
    name = main_part(archive, cap)
    rels = rels_of(archive, name, cap)
    text = read_member(archive, name, cap)
    paragraphs, not_placed = _walked(text, DOCUMENT_ROOT)
    joined = "\n\n".join(paragraphs)
    pieces = split(joined, settings)
    return FileText(
        joined,
        characters(joined, pieces),
        tuple(sorted(not_placed.items())),
        parts_not_read(
            archive,
            name,
            rels,
            {name, PACKAGE_RELS, rels_name(name)},
            TEXT_PARTS,
        ),
    )


def _walked(text: str, root: str) -> tuple[list[str], dict[str, int]]:
    """The paragraphs and the counts of one part, over its events: a stack, never a recursion of ours. An AlternateContent element's first child alone is walked; each later one's text is counted as `alternate copy`, since walking both would place a text box twice."""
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
                # The children seen so far; the first alone is walked.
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
            if buffers and local in ("tab", "ptab"):
                buffers[-1].append("\t")
            elif buffers and local == "noBreakHyphen":
                buffers[-1].append("-")
            elif buffers and local in ("br", "cr"):
                buffers[-1].append("\n")
        else:
            local, suppressed, _ = stack.pop()
            if suppressed:
                not_placed["alternate copy"] = not_placed.get(
                    "alternate copy", 0
                ) + len(element.text or "")
            elif local == "t" and buffers:
                buffers[-1].append(element.text or "")
            elif local == "delText":
                not_placed["deleted text"] = not_placed.get("deleted text", 0) + len(
                    element.text or ""
                )
            elif local == "instrText":
                not_placed["field code"] = not_placed.get("field code", 0) + len(
                    element.text or ""
                )
            elif local == "p" and buffers:
                buffers.pop()
    return ["".join(buffer) for buffer in paragraphs], not_placed
