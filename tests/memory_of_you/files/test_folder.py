"""The walk (SPEC-local-files.md, Task 9, Behaviours 1, 2, 12, 13 and 14): what is opened, what is skipped and counted, the id from the path, the two caps, and the account. Nothing is ever written by a read."""

import os
from hashlib import sha256
from unicodedata import normalize

import pytest

import memory_of_you.files.folder as folder_module
from memory_of_you.errors import MoyError
from memory_of_you.files import READER_VERSION, SKIPPED_REASONS, Document, read_folder
from memory_of_you.files.text_file import FileText, Skipped
from memory_of_you.ingest.settings import IngestSettings
from memory_of_you.ingest.source import Characters

MARKER = "the owner wrote something private"
SETTINGS = IngestSettings()


def write(path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


# ---- Abuse, first: the sentinel in a hidden file ----


def test_hidden_entries_are_never_opened_and_their_sentinel_reaches_nothing(tmp_path):
    write(tmp_path / ".env", f"SECRET={MARKER}")
    write(tmp_path / ".git" / "config", MARKER)
    write(tmp_path / ".ssh" / "id_rsa", MARKER)
    write(tmp_path / "notes.txt", "kept")

    reading = read_folder(tmp_path, SETTINGS)

    (document,) = reading.export.chats
    assert document.path == "notes.txt"
    (line,) = reading.export.messages(document.id)
    assert line.text == "kept"
    assert reading.account.skipped == (("hidden", 3),)
    assert MARKER not in repr(reading)
    assert MARKER not in reading.export.message_count().__str__()


# ---- The folder itself ----


def test_a_folder_that_is_missing_or_not_a_folder_is_not_found(tmp_path):
    with pytest.raises(MoyError) as missing:
        read_folder(tmp_path / "nowhere", SETTINGS)
    assert missing.value.code == "FILES_NOT_FOUND"

    a_file = tmp_path / "a file.txt"
    a_file.write_text("text")
    with pytest.raises(MoyError) as raised:
        read_folder(a_file, SETTINGS)
    assert raised.value.code == "FILES_NOT_FOUND"


def test_the_folder_is_read_whatever_its_own_name_is(tmp_path):
    folder = tmp_path / "any name at all"
    folder.mkdir()
    write(folder / "one.txt", "one")

    reading = read_folder(folder, SETTINGS)

    (document,) = reading.export.chats
    assert document.path == "one.txt"


# ---- The order, the kinds, the pieces ----


def test_entries_are_read_in_sorted_path_order(tmp_path):
    write(tmp_path / "b" / "second.txt", "second")
    write(tmp_path / "a.txt", "first")
    write(tmp_path / "c" / "third.txt", "third")

    reading = read_folder(tmp_path, SETTINGS)

    assert [chat.path for chat in reading.export.chats] == [
        "a.txt",
        "b/second.txt",
        "c/third.txt",
    ]


@pytest.mark.parametrize(
    "name,kind", [("ONE.TXT", "text"), ("notes.Md", "text"), ("no-suffix", None)]
)
def test_the_suffix_names_the_kind_in_any_case_of_letter(tmp_path, name, kind):
    write(tmp_path / name, "text")

    reading = read_folder(tmp_path, SETTINGS)

    if kind is None:
        assert reading.account.skipped == (("unknown kind", 1),)
    else:
        (document,) = reading.export.chats
        assert document.kind == "text"


def test_a_file_s_pieces_are_its_messages_numbered_from_one(tmp_path):
    write(tmp_path / "one.txt", "first paragraph\n\nsecond one")

    reading = read_folder(tmp_path, SETTINGS)

    (document,) = reading.export.chats
    lines = reading.export.messages(document.id)
    assert [(line.id, line.at, line.sender, line.is_mine) for line in lines] == [
        (1, None, "text", None),
        (2, None, "text", None),
    ]
    assert [line.text for line in lines] == ["first paragraph", "second one"]


# ---- What is never opened ----


def test_a_link_out_and_a_link_to_the_folder_itself_are_links(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    write(outside / "secret.txt", MARKER)
    folder = tmp_path / "the folder"
    folder.mkdir()
    write(folder / "one.txt", "one")
    os.symlink(outside / "secret.txt", folder / "out.txt")
    os.symlink(folder, folder / "self")

    reading = read_folder(folder, SETTINGS)

    assert reading.account.skipped == (("link", 2),)
    assert MARKER not in repr(reading)


def test_a_pipe_named_like_a_note_is_never_opened(tmp_path):
    os.mkfifo(tmp_path / "note.txt")
    write(tmp_path / "one.txt", "one")

    reading = read_folder(tmp_path, SETTINGS)

    assert reading.account.skipped == (("not a regular file", 1),)


@pytest.mark.parametrize(
    "name",
    ["broken\nname.txt", os.fsdecode(b"caf\xe9.txt"), "zero\u200bwidth.txt"],
)
def test_a_name_that_breaks_the_header_is_a_name(tmp_path, name):
    write(tmp_path / name, "text")
    write(tmp_path / "one.txt", "one")

    reading = read_folder(tmp_path, SETTINGS)

    assert reading.account.skipped == (("name", 1),)
    shown = repr(reading).encode()
    for form in (
        name.encode("utf-8", "replace"),
        name.encode("utf-8", "surrogateescape"),
    ):
        assert form not in shown


# ---- The walk goes on ----


def test_a_file_that_disappears_between_listing_and_reading_is_counted(
    tmp_path, monkeypatch
):
    write(tmp_path / "gone.txt", "vanishing")
    write(tmp_path / "one.txt", "one")

    def vanishing(path, kind, settings):
        if path.name == "gone.txt":
            path.unlink()
            raise Skipped("unreadable")
        from memory_of_you.files.text_file import read_file as reading

        return reading(path, kind, settings)

    monkeypatch.setattr(folder_module, "read_file", vanishing)

    reading = read_folder(tmp_path, SETTINGS)

    assert reading.account.skipped == (("unreadable", 1),)
    (document,) = reading.export.chats
    assert document.path == "one.txt"


def test_a_folder_that_cannot_be_listed_is_counted_and_the_walk_goes_on(tmp_path):
    write(tmp_path / "locked" / "hidden.txt", "text")
    write(tmp_path / "one.txt", "one")
    os.chmod(tmp_path / "locked", 0o000)
    try:
        reading = read_folder(tmp_path, SETTINGS)
    finally:
        os.chmod(tmp_path / "locked", 0o700)

    assert reading.account.skipped == (("unreadable", 1),)
    (document,) = reading.export.chats
    assert document.path == "one.txt"


# ---- The id ----


def test_an_id_is_the_first_six_bytes_of_the_path_s_digest_in_nfc():
    from memory_of_you.files.folder import _file_id

    expected = int.from_bytes(
        sha256(normalize("NFC", "notes/ideas.md").encode("utf-8")).digest()[:6], "big"
    )

    assert _file_id("notes/ideas.md") == expected


def test_an_id_survives_a_touch_and_a_copy_and_moves_with_a_name():
    from memory_of_you.files.folder import _file_id

    assert _file_id("notes/ideas.md") == _file_id("notes/ideas.md")
    assert _file_id("notes/ideas.md") != _file_id("notes/other.md")
    assert _file_id("ideas.md") != _file_id("notes/ideas.md")
    assert _file_id("café.txt") == _file_id(normalize("NFD", "café.txt"))


def test_two_entries_with_one_id_are_refused_and_nothing_is_written(
    tmp_path, monkeypatch
):
    # file4 and file27 share the first byte of their digest, so an id narrowed
    # to 8 bits makes them one.
    write(tmp_path / "file4.txt", "one")
    write(tmp_path / "file27.txt", "two")

    monkeypatch.setattr(
        folder_module,
        "_file_id",
        lambda path: int.from_bytes(
            sha256(normalize("NFC", path).encode("utf-8")).digest()[:1], "big"
        ),
    )

    with pytest.raises(MoyError) as raised:
        read_folder(tmp_path, SETTINGS)

    assert raised.value.code == "FILES_ID_CLASH"
    assert not (tmp_path / "data").exists()


def test_an_nfc_name_is_what_the_header_and_the_id_keep(tmp_path):
    write(tmp_path / normalize("NFD", "café.txt"), "text")

    reading = read_folder(tmp_path, SETTINGS)

    (document,) = reading.export.chats
    assert document.path == normalize("NFC", "café.txt")
    from memory_of_you.files.folder import _file_id

    assert document.id == _file_id(normalize("NFC", "café.txt"))


# ---- The two caps ----


def test_a_file_over_the_cap_is_too_large_and_is_never_opened(tmp_path, monkeypatch):
    write(tmp_path / "big.txt", "x" * 200)
    write(tmp_path / "one.txt", "one")

    from memory_of_you.files.text_file import read_file as real_read_file

    def refusing(path, kind, settings):
        assert path.name != "big.txt", "the file over the cap was opened"
        return real_read_file(path, kind, settings)

    monkeypatch.setattr(folder_module, "read_file", refusing)
    settings = IngestSettings(files_max_bytes=100)

    reading = read_folder(tmp_path, settings)

    assert reading.account.skipped == (("too large", 1),)


def test_text_over_the_total_cap_stops_the_run_before_anything_is_written(tmp_path):
    write(tmp_path / "one.txt", "x" * 300)
    write(tmp_path / "two.txt", "y" * 300)
    settings = IngestSettings(files_max_total_bytes=500)

    with pytest.raises(MoyError) as raised:
        read_folder(tmp_path, settings)

    assert raised.value.code == "FILES_TOO_LARGE"
    assert raised.value.message == "The folder holds more text than one run reads"
    assert "600" in raised.value.hint
    assert "500" in raised.value.hint


# ---- The account ----


def test_the_account_sums_the_readings_and_the_skips(tmp_path, monkeypatch):
    write(tmp_path / "one.txt", "one two")
    write(tmp_path / "big.docx", "irrelevant")

    def counted(path, kind, settings):
        if path.name == "big.docx":
            return FileText(
                "irrelevant",
                Characters(placed=10, whitespace=1, separators=0),
                not_placed=(("deleted text", 4),),
                parts_not_read=(("header", 2),),
                notes=3,
            )
        raise Skipped("undecodable")

    monkeypatch.setattr(folder_module, "read_file", counted)

    reading = read_folder(tmp_path, SETTINGS)

    assert reading.account.skipped == (("undecodable", 1),)
    assert reading.account.characters == Characters(placed=10, whitespace=1)
    assert reading.account.not_placed == (("deleted text", 4),)
    assert reading.account.parts_not_read == (("header", 2),)
    assert reading.account.notes == 3


def test_the_reading_was_read_with_the_reader_s_version_and_the_two_settings(tmp_path):
    write(tmp_path / "one.txt", "one")
    settings = IngestSettings(files_max_bytes=1024, files_encoding="latin-1")

    reading = read_folder(tmp_path, settings)

    assert reading.read_with == (READER_VERSION, "1024", "latin-1")


def test_the_reasons_are_in_skipped_reasons_order_with_zero_counts_left_out(tmp_path):
    os.mkfifo(tmp_path / "note.txt")
    write(tmp_path / ".hidden", "text")
    write(tmp_path / "broken\nname.txt", "text")
    write(tmp_path / "one.txt", "kept")

    reading = read_folder(tmp_path, SETTINGS)

    assert [reason for reason, _ in reading.account.skipped] == [
        reason
        for reason in SKIPPED_REASONS
        if reason in ("hidden", "name", "not a regular file")
    ]


# ---- read_folder exports the documents ----


def test_a_document_is_a_conversation_of_the_export(tmp_path):
    write(tmp_path / "notes" / "ideas.md", "the train\n\nthe seats")

    reading = read_folder(tmp_path, SETTINGS)

    (document,) = reading.export.chats
    assert isinstance(document, Document)
    assert (document.path, document.kind) == ("notes/ideas.md", "text")
    assert document.id == reading.export.messages(document.id)[0].chat_id
    assert reading.export.owner_id is None


def test_a_file_that_was_read_and_holds_no_text_is_no_text(tmp_path):
    write(tmp_path / "empty.txt", "")

    reading = read_folder(tmp_path, SETTINGS)

    assert reading.account.skipped == (("no text", 1),)
    assert reading.export.chats == []


def test_an_encrypted_pdf_is_the_reader_s_reason(tmp_path):
    from io import BytesIO

    from pypdf import PdfWriter

    from tests.memory_of_you.files.test_pdf_file import pdf as a_pdf

    writer = PdfWriter()
    writer.append(BytesIO(a_pdf("sealed")))
    writer.encrypt("secret")
    sealed = BytesIO()
    writer.write(sealed)
    path = tmp_path / "sealed.pdf"
    path.write_bytes(sealed.getvalue())
    write(tmp_path / "one.txt", "one")

    reading = read_folder(tmp_path, SETTINGS)

    assert reading.account.skipped == (("encrypted", 1),)
    (document,) = reading.export.chats
    assert document.path == "one.txt"
