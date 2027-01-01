"""A document to a conversation (SPEC-telegram-media.md, Task 9): the id by `local-files`' rule, the name tidied to one line and 120 characters, the form `plan_chat` reads before its source's, and the boundary of `read_file` the step stands on."""

from datetime import UTC, datetime

from memory_of_you.files import Skipped, file_id, kind_of
from memory_of_you.files.text_file import read_file
from memory_of_you.ingest.episodes import EpisodeHeader, parse_body, render_body
from memory_of_you.ingest.settings import IngestSettings
from memory_of_you.media.documents import conversation
from memory_of_you.telegram_export.model import (
    DocumentConversation,
    Media,
    Message,
    MessageKind,
)

AT = datetime(2025, 3, 2, 14, 22, 5, tzinfo=UTC)


def _carrier(path: str = "files/notes.txt", name: str | None = "notes.txt") -> Message:
    return Message(
        chat_id=123,
        id=4567,
        at=AT,
        kind=MessageKind.MESSAGE,
        sender_id="user9",
        sender="Ann",
        is_mine=False,
        text="[file] notes.txt",
        reply_to=None,
        edited_at=None,
        forwarded_from="Bob",
        media_type=None,
        media=Media(
            key="file",
            path=path,
            name=name,
            mime_type=None,
            size=None,
            duration=None,
            width=None,
            height=None,
        ),
    )


def _file_text(tmp_path, data: str):
    path = tmp_path / "notes.txt"
    path.write_text(data, encoding="utf-8")
    return read_file(path, "text", IngestSettings())


def test_the_conversation_of_a_document(tmp_path):
    settings = IngestSettings()
    file_text = _file_text(tmp_path, "First line.\n\nSecond one.\n")

    chat, messages = conversation(_carrier(), file_text, settings)

    assert isinstance(chat, DocumentConversation)
    assert chat.id == file_id("files/notes.txt")
    assert chat.name == "notes.txt"
    assert chat.kind == "document"
    assert chat.form == "document"
    assert [message.text for message in messages] == ["First line.", "Second one."]
    first = messages[0]
    assert first.chat_id == chat.id
    assert first.id == 1
    assert first.at == AT
    assert first.kind is MessageKind.MESSAGE
    assert (first.sender_id, first.sender, first.is_mine) == ("user9", "Ann", False)
    assert first.forwarded_from == "Bob"
    assert first.reply_to is None
    assert first.edited_at is None
    assert first.media_type is None


def test_a_document_without_a_name_has_no_name(tmp_path):
    settings = IngestSettings()
    file_text = _file_text(tmp_path, "Words.\n")

    chat, _ = conversation(_carrier(name=None), file_text, settings)

    assert chat.name is None


def test_a_long_name_is_tidied_to_one_line_and_120_characters(tmp_path):
    settings = IngestSettings()
    file_text = _file_text(tmp_path, "Words.\n")

    chat, _ = conversation(
        _carrier(name="report \r\n with breaks" + "!" * 200), file_text, settings
    )

    # The cut falls at the word's end before the cap: one line, at most 120.
    assert chat.name == "report with"
    assert len(chat.name) == 11


def test_the_lines_render_with_the_carriers_time_and_label(tmp_path):
    settings = IngestSettings()
    file_text = _file_text(tmp_path, "First line.\n\nSecond one.\n")
    chat, messages = conversation(_carrier(), file_text, settings)

    body = render_body(EpisodeHeader(chat.id, chat.name, "document"), messages)
    parsed = parse_body(body)

    assert parsed.header.chat_id == chat.id
    assert parsed.header.chat_name == "notes.txt"
    assert parsed.header.kind == "document"
    assert parsed.lines[0].at == AT
    assert parsed.lines[0].sender == "Ann"
    assert parsed.lines[1].text == "Second one."


# ---- The helpers, public under the carry's names ----


def test_the_kind_is_named_by_the_suffix_in_any_case():
    assert kind_of("notes.txt") == "text"
    assert kind_of("notes.md") == "text"
    assert kind_of("report.PDF") == "pdf"
    assert kind_of("slides.Pptx") == "pptx"


def test_a_name_of_another_kind_has_no_kind():
    assert kind_of("notes.xyz") is None


def test_a_name_without_a_suffix_has_no_kind():
    assert kind_of("noname") is None


# ---- The boundary the step stands on ----


def test_a_skipped_file_is_raised_under_its_own_reason(tmp_path):
    settings = IngestSettings()
    path = tmp_path / "mark.txt"
    # A UTF-32 mark is undecodable by the rule of `local-files`.
    path.write_bytes(b"\xff\xfe\x00\x00" + b"hidden")

    try:
        read_file(path, "text", settings)
        raised = None
    except Skipped as skipped:
        raised = skipped

    assert raised is not None
    assert raised.reason == "undecodable"


def test_a_blank_text_is_no_text(tmp_path):
    file_text = _file_text(tmp_path, "\n\n   \n")

    assert file_text.text.strip() == ""
