"""The promises the module makes to the rest of the project: every entry is counted, nothing personal reaches a log, and only the contract's names leave."""

import dataclasses
import logging
from collections import Counter
from types import ModuleType
from typing import Any

import memory_of_you.telegram_export
from memory_of_you.telegram_export import Export, Message, MessageKind, load_export
from tests.memory_of_you.telegram_export import fixtures

# The names of the contract in SPEC-telegram-export.md; a change here is a change to that.
CONTRACT = {
    "Chat",
    "ChatKind",
    "Export",
    "ExportError",
    "Message",
    "MessageKind",
    "load_export",
}


def every_entity() -> list[dict[str, Any]]:
    """One entity of every documented type, as the exporter shapes them."""
    return [
        {"type": type_value, "text": piece, **extra}
        for type_value, extra, piece, _ in fixtures.DOCUMENTED_ENTITIES
    ]


def export_of_everything() -> dict[str, Any]:
    """Two chats and one left chat that together carry everything the spec lists, in no particular order."""
    return fixtures.whole_account_export(
        chats=[
            fixtures.chat(
                1,
                fixtures.CHAT_MARKER,
                "private_group",
                [
                    # A service entry with members, an unsupported one, a message
                    # with a negative id whose array text holds every entity
                    # type, and a message of array text.
                    fixtures.service(
                        9,
                        "1609495400",
                        actor=fixtures.SENDER_MARKER,
                        actor_id="user7",
                        action="invite_members",
                        members=["A member", "Another member"],
                    ),
                    {"id": 8, "type": "unsupported"},
                    fixtures.message(
                        -1000000001,
                        "1609495300",
                        sender=fixtures.SENDER_MARKER,
                        from_id="user7",
                        reply_to_message_id=-1000000005,
                        text=every_entity(),
                    ),
                    fixtures.message(
                        7,
                        "1609495200",
                        sender=fixtures.SENDER_MARKER,
                        from_id="channel3",
                        text=["See ", {"type": "bold", "text": "this"}, " now"],
                    ),
                ],
            ),
            fixtures.chat(
                2,
                None,
                "saved_messages",
                [
                    # Media in front of a string text, the same id a second
                    # time, a type the exporter never wrote, and a rich message.
                    fixtures.message(
                        4,
                        "1609495260",
                        sender=fixtures.SENDER_MARKER,
                        from_id="user5",
                        text=fixtures.TEXT_MARKER,
                        file="files/voice_4.ogg",
                        media_type="voice_message",
                    ),
                    fixtures.message(
                        4,
                        "1609495270",
                        sender=fixtures.SENDER_MARKER,
                        from_id="user5",
                        text="the same id again",
                    ),
                    {
                        "id": 6,
                        "type": "screenshot",
                        "date_unixtime": "1609495280",
                        "from": fixtures.SENDER_MARKER,
                        "from_id": "user5",
                    },
                    {
                        "id": 5,
                        "type": "message",
                        "date_unixtime": "1609495290",
                        "from": fixtures.SENDER_MARKER,
                        "from_id": "user5",
                        "rich_message": {"blocks": []},
                    },
                ],
            ),
        ],
        left_chats=[
            fixtures.chat(
                3,
                fixtures.CHAT_MARKER,
                "public_channel",
                [
                    # A service entry with an information text, one with an
                    # action and no actor, and a photo with a caption.
                    fixtures.service(
                        3,
                        "1609495500",
                        actor=fixtures.SENDER_MARKER,
                        actor_id="user7",
                        information_text="a custom action",
                    ),
                    fixtures.service(
                        2,
                        "1609495600",
                        action="send_payment",
                        amount="1",
                        currency="USD",
                    ),
                    fixtures.message(
                        1,
                        "1609495700",
                        sender=fixtures.SENDER_MARKER,
                        from_id="user5",
                        text="a left chat",
                        photo="photos/photo_1.jpg",
                    ),
                ],
            )
        ],
        user_id=5,
    )


# Every `(chat id, message id)` the export above places, the repeated one twice.
PLACED = [
    (1, 9),
    (1, 8),
    (1, -1000000001),
    (1, 7),
    (2, 4),
    (2, 4),
    (2, 6),
    (2, 5),
    (3, 3),
    (3, 2),
    (3, 1),
]


def messages_of(export: Export) -> list:
    """Every message of an export, left chats and repeated ids included."""
    return [message for chat in export.chats for message in export.messages(chat.id)]


def test_an_export_of_everything_parses_to_its_entries_with_every_pair_kept(
    tmp_path,
):
    fixtures.write_document(tmp_path, export_of_everything())

    export = load_export(tmp_path)

    messages = messages_of(export)
    assert export.message_count() == len(PLACED)
    assert len(messages) == len(PLACED)
    assert Counter((message.chat_id, message.id) for message in messages) == Counter(
        PLACED
    )
    assert Counter(message.kind for message in messages) == {
        MessageKind.MESSAGE: 6,
        MessageKind.SERVICE: 3,
        MessageKind.UNSUPPORTED: 2,
    }
    assert export.duplicate_id_counts() == {2: 1}


def test_no_log_record_carries_a_chat_a_sender_or_message_text(tmp_path, caplog):
    # The folder is named after a chat, so a record that echoed the path would show it.
    export_dir = tmp_path / fixtures.CHAT_MARKER
    fixtures.write_document(
        export_dir,
        fixtures.whole_account_export(
            chats=[
                fixtures.chat(
                    1,
                    fixtures.CHAT_MARKER,
                    "private_group",
                    [
                        fixtures.message(
                            1,
                            "1609495200",
                            sender=fixtures.SENDER_MARKER,
                            from_id="user7",
                            text=fixtures.TEXT_MARKER,
                            file=f"files/{fixtures.TEXT_MARKER}.pdf",
                        ),
                        fixtures.message(
                            2,
                            "1609495260",
                            sender=fixtures.SENDER_MARKER,
                            from_id="user7",
                            text=[
                                "See ",
                                {
                                    "type": "text_link",
                                    "text": fixtures.SENDER_MARKER,
                                    "href": "https://example.org",
                                },
                            ],
                        ),
                        fixtures.service(
                            3,
                            "1609495300",
                            actor=fixtures.SENDER_MARKER,
                            actor_id="user7",
                            action="invite_members",
                            members=[fixtures.SENDER_MARKER],
                        ),
                    ],
                )
            ],
            user_id=5,
        ),
    )
    caplog.set_level(logging.DEBUG)

    export = load_export(export_dir)

    # The markers were there to leak: each is in what came back.
    texts = [message.text for message in messages_of(export)]
    assert any(fixtures.TEXT_MARKER in text for text in texts)
    assert any(fixtures.SENDER_MARKER in text for text in texts)
    assert fixtures.CHAT_MARKER in [chat.name for chat in export.chats]
    for marker in fixtures.MARKERS:
        assert marker not in caplog.text


def test_the_package_hands_out_the_contract_and_nothing_else():
    package = memory_of_you.telegram_export

    assert set(package.__all__) == CONTRACT
    assert len(package.__all__) == len(CONTRACT)
    for name in CONTRACT:
        assert hasattr(package, name), name
    for name, value in vars(package).items():
        if name.startswith("_"):
            continue
        if isinstance(value, ModuleType):
            home = value.__name__
        else:
            home = getattr(value, "__module__", None) or type(value).__module__
        assert home.startswith("memory_of_you"), (name, home)


def test_a_message_has_thirteen_fields_with_media_last():
    fields = [field.name for field in dataclasses.fields(Message)]

    assert len(fields) == 13
    assert fields[-1] == "media"
