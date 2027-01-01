"""What the parser carries of a media key (SPEC-telegram-media.md, Task 2): a `Media` of the key's facts, the exporter's sentence kept as written, and the file never opened.

Every test makes its own export of a few entries; no real export is read.
"""

import dataclasses

import pytest

from memory_of_you.telegram_export import Message, MessageKind, load_export
from memory_of_you.telegram_export.model import Media
from tests.memory_of_you.telegram_export import fixtures

# The exporter's sentence for a file the export does not hold, written into
# the media key in the path's place (Source facts, 21).
SENTENCE = "(File not included. Change data exporting settings to download.)"


def _first(tmp_path, *messages):
    """The first message of a one-chat export built here."""
    document = fixtures.whole_account_export(
        chats=[fixtures.chat(101, None, "private_group", list(messages))]
    )
    fixtures.write_document(tmp_path, document)
    return load_export(tmp_path).messages(101)[0]


def _document(tmp_path, **fields):
    return _first(
        tmp_path,
        fixtures.message(5, "1609495260", sender="Ann", from_id="user1", **fields),
    )


def test_a_document_gives_a_media_of_the_file_facts(tmp_path):
    message = _document(
        tmp_path,
        file="files/notes.txt",
        file_name="notes.txt",
        mime_type="text/plain",
        file_size=1024,
    )

    media = message.media
    assert media is not None
    assert media.key == "file"
    assert media.path == "files/notes.txt"
    assert media.name == "notes.txt"
    assert media.mime_type == "text/plain"
    assert media.size == 1024
    assert media.duration is None
    assert media.width is None
    assert media.height is None
    assert media.included is True


def test_a_document_with_both_dimensions_carries_both(tmp_path):
    message = _document(
        tmp_path, file="files/clip.mp4", media_type="video_file", width=640, height=480
    )

    assert (message.media.width, message.media.height) == (640, 480)


@pytest.mark.parametrize(
    "media_type",
    [
        "voice_message",
        "sticker",
        "video_message",
        "animation",
        "video_file",
        "audio_file",
    ],
)
def test_a_voice_message_and_every_other_document_kind_carry_a_media_of_key_file(
    tmp_path, media_type
):
    message = _document(
        tmp_path,
        file="files/sent.mp3",
        media_type=media_type,
        mime_type="audio/mp3",
        file_size=4096,
        duration_seconds=30,
    )

    media = message.media
    assert media is not None
    assert media.key == "file"
    assert media.name is None
    assert media.mime_type == "audio/mp3"
    assert media.size == 4096
    assert media.duration == 30


def test_a_voice_message_reads_its_type_and_duration(tmp_path):
    message = _document(
        tmp_path,
        file="voice_messages/audio_2025-03-02.ogg",
        media_type="voice_message",
        mime_type="audio/ogg",
        file_size=20480,
        duration_seconds=45,
    )

    assert message.media_type == "voice_message"
    assert message.media.duration == 45


def test_a_photo_gives_a_media_of_the_photo_facts(tmp_path):
    message = _document(
        tmp_path,
        photo="photos/photo_1@01-01-2025_12-00-00.jpg",
        photo_file_size=98304,
        width=1280,
        height=960,
    )

    media = message.media
    assert media is not None
    assert media.key == "photo"
    assert media.path == "photos/photo_1@01-01-2025_12-00-00.jpg"
    assert media.name is None
    assert media.mime_type is None
    assert media.size == 98304
    assert media.duration is None
    assert (media.width, media.height) == (1280, 960)
    assert media.included is True


def test_a_photo_with_one_of_width_and_height_carries_neither(tmp_path):
    message = _document(
        tmp_path, photo="photos/photo_2@01-01-2025_12-00-00.jpg", width=800
    )

    assert (message.media.width, message.media.height) == (None, None)


def test_an_exporter_sentence_is_kept_as_written_and_not_included(tmp_path):
    message = _document(
        tmp_path, file=SENTENCE, file_name="big.mp4", media_type="video_file"
    )

    assert message.media.path == SENTENCE
    assert message.media.included is False


def test_a_message_with_no_medium_carries_none(tmp_path):
    message = _document(tmp_path, text="plain words")

    assert message.media is None


def test_a_service_message_carries_none(tmp_path):
    message = _first(
        tmp_path,
        fixtures.service(
            9, "1609495264", actor="Ann", actor_id="user1", action="joined_group"
        ),
    )

    assert message.media is None


def test_media_is_frozen():
    media = Media(
        key="file",
        path="files/notes.txt",
        name=None,
        mime_type=None,
        size=None,
        duration=None,
        width=None,
        height=None,
    )
    with pytest.raises(dataclasses.FrozenInstanceError):
        media.path = "files/other.txt"


def test_a_message_defaults_to_no_media():
    message = Message(
        chat_id=1,
        id=2,
        at=None,
        kind=MessageKind.MESSAGE,
        sender_id=None,
        sender=None,
        is_mine=None,
        text="hello",
        reply_to=None,
        edited_at=None,
        forwarded_from=None,
        media_type=None,
    )

    assert message.media is None
