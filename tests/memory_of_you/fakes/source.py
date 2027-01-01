"""The synthetic source the `sources` module is built against: a made-up format read into the canonical stream, for the tests alone and never under `src/` (SPEC-sources.md, The synthetic source)."""

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from memory_of_you.errors import MoyError
from memory_of_you.ingest.settings import IngestSettings
from memory_of_you.ingest.source import Account, Reading, Source
from memory_of_you.telegram_export import Export, Message, MessageKind

SAMPLE_FILE = "sample.json"
SAMPLE_DOCUMENT = {
    "threads": [
        {
            "id": 7,
            "name": "Trip plans",
            "lines": [
                {"id": 1, "at": "2024-05-03T09:00:00Z", "text": "Book the train"}
            ],
        }
    ]
}


@dataclass(frozen=True, slots=True)
class Thread:
    """A conversation of the sample: an id, a name and the kind `thread`."""

    id: int
    name: str | None
    kind: str = "thread"


def write_sample(folder: Path, document: dict | None = None) -> Path:
    """Store `document`, or the sample's one thread, as the folder's `sample.json`."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / SAMPLE_FILE
    path.write_text(
        json.dumps(SAMPLE_DOCUMENT if document is None else document), encoding="utf-8"
    )
    return path


def read_sample(folder: Path, settings: IngestSettings) -> Reading:
    """The folder's `sample.json` as a reading: each thread a conversation of kind `thread`, each line a message that is the owner's own, and an empty account, since the sample places every line it parses."""
    try:
        document = json.loads((folder / SAMPLE_FILE).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise MoyError(
            "SAMPLE_NOT_FOUND",
            "The folder holds no sample.json",
            "Point at a folder holding sample.json",
        ) from None
    threads = [Thread(int(raw["id"]), raw.get("name")) for raw in document["threads"]]
    export = Export(
        owner_id=1,
        chats=threads,
        _messages={
            thread.id: tuple(
                Message(
                    chat_id=thread.id,
                    id=int(line["id"]),
                    at=None if "at" not in line else datetime.fromisoformat(line["at"]),
                    kind=MessageKind.MESSAGE,
                    sender_id="user1",
                    sender=None,
                    is_mine=True,
                    text=line["text"],
                    reply_to=None,
                    edited_at=None,
                    forwarded_from=None,
                    media_type=None,
                )
                for line in raw["lines"]
            )
            for thread, raw in zip(threads, document["threads"], strict=True)
        },
    )
    return Reading(export, Account(), ())


def sample_fingerprint(folder: Path, reading: Reading) -> str:
    """What ties a journal to one folder: the sample file's size and modification time, then the thread and line counts."""
    export = reading.export
    stat = (folder / SAMPLE_FILE).stat()
    return f"{stat.st_size}:{stat.st_mtime_ns}:{len(export.chats)}:{export.message_count()}"


SAMPLE = Source("sample", "Sample", "Sample thread", read_sample, sample_fingerprint)
