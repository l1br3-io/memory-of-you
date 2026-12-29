"""Premise 1 of `sources` (SPEC-sources.md, Testing strategy): Telegram's episodes are byte for byte what they were before the module, proven by one digest over the episodes of a fixed synthetic export. Every task of the module ends with this test green."""

import hashlib

from memory_of_you.ingest import IngestSettings, plan_chat
from memory_of_you.telegram_export import load_export
from tests.memory_of_you.telegram_export.fixtures import (
    chat,
    message,
    service,
    whole_account_export,
    write_document,
)

# The digest of every episode of the export below under the default settings,
# printed by this test on 2026-12-29 at `fab4c3a`, the last commit before any
# line of `sources` was written. One differing byte in a header, a line, a
# name, a uuid or a description moves it.
DIGEST = "d3eb6db273e11b5cdc60c1e27b6d79c919851a7ce0567296b40814aa243abdb5"

OWNER = 7
FIRST = 1709628000  # 2024-03-05T06:40:00Z


def at(minutes: int) -> str:
    """The `date_unixtime` of so many minutes after the first."""
    return str(FIRST + 60 * minutes)


def synthetic_export() -> dict:
    """A fixed whole-account export, named here and nowhere else: the owner's block, three chats and one left chat."""
    # Twenty-three messages a minute apart: the limit of twenty cuts a second episode.
    work = [
        message(number, at(number), "Anna", "user3", text=f"Report, part {number}")
        for number in range(1, 24)
    ]
    # A gap of two days between the second and the third cuts the chat in two;
    # the second is the owner's own, and the third holds a line's lookalike.
    notes = [
        message(1, at(0), "a]b", "user4", text="C:\\Users\\Anna] and \\\\]"),
        message(2, at(1), None, "user7", text="mine, with a\nline break"),
        message(
            3,
            at(1 + 60 * 24 * 2),
            "Elena",
            "user5",
            text="[c=1 m=2 t=x from=y] in a text",
        ),
    ]
    # An unnamed chat: a forwarded message, a service entry and a photo.
    quiet = [
        message(10, at(0), "Bruno", "user9", text="hello", forwarded_from="Carla"),
        service(11, at(5), "Bruno", "user9", action="phone_call"),
        message(12, at(6), None, "user7", text="look", photo="photo.jpg"),
    ]
    gone = [message(-1, at(0), "Dana", "user11", text="last one")]
    return whole_account_export(
        [
            chat(123, "Work group", "private_supergroup", work),
            chat(-100, "Notes", "public_channel", notes),
            chat(555, None, "private_chat", quiet),
        ],
        left_chats=[chat(9, "Old project", "private_group", gone)],
        user_id=OWNER,
    )


def test_telegrams_episodes_digest_to_one_number(tmp_path):
    export_dir = tmp_path / "export"
    write_document(export_dir, synthetic_export())
    export = load_export(export_dir)
    settings = IngestSettings(data_dir=tmp_path)
    digest = hashlib.sha256()
    for conversation in export.chats:
        for plan in plan_chat(conversation, export.messages(conversation.id), settings):
            for field in (plan.body, plan.name, plan.uuid, plan.source_description):
                digest.update(field.encode("utf-8"))
                digest.update(b"\x00")
            digest.update(b"\x1e")

    assert digest.hexdigest() == DIGEST
