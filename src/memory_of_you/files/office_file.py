"""An Office package: a Word or PowerPoint file read with `zipfile` and ElementTree over the bytes, never extracted to disk, no member executed, each member checked by its declared size before it is read and read to a bound. The main part is found by its relationship, the way both libraries find their own way, and a document type definition is refused before any part is parsed."""

import io
import posixpath
import zipfile
from dataclasses import dataclass
from xml.etree import ElementTree

from memory_of_you.files.text_file import Skipped

# The relationship the package's own `.rels` names its main part by.
OFFICE_DOCUMENT = (
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
)
_RELATIONSHIP_TAG = (
    "{http://schemas.openxmlformats.org/package/2006/relationships}Relationship"
)
_DOCTYPE = "<!DOCTYPE"

# The root element a part must have (decision 15), so a file of a form this
# build does not know is never mistaken for an empty one.
_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
DOCUMENT_ROOT = f"{{{_W}}}document"
PRESENTATION_ROOT = f"{{{_P}}}presentation"
SLIDE_ROOT = f"{{{_P}}}sld"

# The package's own relationships, beside everything.
PACKAGE_RELS = "_rels/.rels"


@dataclass(frozen=True, slots=True)
class Relationship:
    """One relationship: what it is for, what it names, and whether its target is beyond the package, which is never followed."""

    id: str
    type: str
    target: str
    external: bool


def open_package(data: bytes) -> zipfile.ZipFile:
    """The package over the bytes; anything that is not a package is `unreadable`, raised outside the block that caught the zipfile's error."""
    failure = None
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except Exception:  # noqa: BLE001
        failure = "unreadable"
    if failure is not None:
        raise Skipped(failure)
    return archive


def read_member(archive: zipfile.ZipFile, name: str, cap: int) -> str:
    """One member, decoded: nothing over the cap is read, and a header that lies is found at the cap plus one byte. Over the cap is `too large`; a zipfile error, a member the package does not hold, a decoding error or a document type definition is `unreadable`, raised outside the blocks that caught them, so nothing is parsed."""
    info = None
    try:
        info = archive.getinfo(name)
    except KeyError:
        pass
    if info is not None and info.file_size > cap:
        raise Skipped("too large")
    data = None
    failure = None
    if info is None:
        failure = "unreadable"
    else:
        try:
            with archive.open(name) as member:
                data = member.read(cap + 1)
        except Exception:  # noqa: BLE001
            failure = "unreadable"
    if data is not None and len(data) > cap:
        failure = "too large"
    text = None
    if data is not None and failure is None:
        try:
            text = data.decode("utf-8", "strict")
        except UnicodeDecodeError:
            failure = "unreadable"
    if text is not None and _DOCTYPE in text:
        failure = "unreadable"
    if failure is not None or text is None:
        raise Skipped(failure or "unreadable")
    return text


def rels_name(part: str) -> str:
    """The rels file beside `part`: the package's own at `_rels/.rels` for the empty name."""
    if part:
        return posixpath.join(
            posixpath.dirname(part), "_rels", posixpath.basename(part) + ".rels"
        )
    return PACKAGE_RELS


def rels_of(archive: zipfile.ZipFile, part: str, cap: int) -> dict[str, Relationship]:
    """The relationships beside `part`, by their id. A rels file the package does not hold leaves none, and one that cannot be read is `unreadable`."""
    name = rels_name(part)
    try:
        archive.getinfo(name)
    except KeyError:
        return {}
    return _relationships(read_member(archive, name, cap))


def main_part(archive: zipfile.ZipFile, cap: int) -> str:
    """The part the package's officeDocument relationship names, resolved against the package root; a relationship with `TargetMode="External"` is never followed, and none naming the main part is `unreadable`."""
    for relationship in rels_of(archive, "", cap).values():
        if relationship.type == OFFICE_DOCUMENT and not relationship.external:
            return resolve("", relationship.target)
    raise Skipped("unreadable")


def read_main_part(
    archive: zipfile.ZipFile, cap: int, root: str
) -> tuple[str, ElementTree.Element]:
    """The main part, parsed, whose root is the one the format has: anything else, a form this build does not know included, is `unreadable` and nothing of it is walked."""
    name = main_part(archive, cap)
    element = parsed(read_member(archive, name, cap))
    if element.tag != root:
        raise Skipped("unreadable")
    return name, element


def parsed(text: str) -> ElementTree.Element:
    """The part's text parsed with ElementTree; a parse error is `unreadable`, raised outside the block that caught it."""
    element = None
    try:
        element = ElementTree.fromstring(text)
    except ElementTree.ParseError:
        pass
    if element is None:
        raise Skipped("unreadable")
    return element


def resolve(owner: str, target: str) -> str:
    """A relationship's target as a part name, resolved as both libraries do, with `posixpath`: a relative one against the owner's folder, an absolute one from the package root."""
    if target.startswith("/"):
        return posixpath.normpath(target[1:])
    return posixpath.normpath(posixpath.join(posixpath.dirname(owner), target))


def walked(text: str, root: str) -> list[tuple[str, ElementTree.Element]]:
    """A part's start and end events in document order, its root the one the format has: a walk is a stack over these, never a recursion of ours. A parse error, a member the package does not hold aside, is `unreadable`, and so is a foreign root, a form this build does not know included."""
    parser = ElementTree.XMLPullParser(events=("start", "end"))
    events = None
    try:
        parser.feed(text)
        events = list(parser.read_events())
        parser.close()
    except ElementTree.ParseError:
        pass
    if events is None or not events or events[0][1].tag != root:
        raise Skipped("unreadable")
    return events


def parts_not_read(
    archive: zipfile.ZipFile,
    owner: str,
    rels: dict[str, Relationship],
    parsed_names: set[str],
    text_parts: tuple[str, ...],
) -> tuple[tuple[str, int], ...]:
    """Every member the walk did not parse, counted by the last word of its relationship's type when that word names text of its own, and `other` otherwise; sorted by name. A relationship whose target is beyond the package is never followed."""
    named: dict[str, str] = {}
    for relationship in rels.values():
        if relationship.external:
            continue
        word = relationship.type.rsplit("/", 1)[-1]
        if word in text_parts:
            named[resolve(owner, relationship.target)] = word
    counts: dict[str, int] = {}
    for member in archive.namelist():
        if member in parsed_names:
            continue
        what = named.get(member, "other")
        counts[what] = counts.get(what, 0) + 1
    return tuple(sorted(counts.items()))


def _relationships(text: str) -> dict[str, Relationship]:
    """The relationships of one parsed rels file, by their id."""
    return {
        relationship.get("Id", ""): Relationship(
            relationship.get("Id", ""),
            relationship.get("Type", ""),
            relationship.get("Target", ""),
            relationship.get("TargetMode", "Internal") == "External",
        )
        for relationship in parsed(text)
        if relationship.tag == _RELATIONSHIP_TAG
    }
