"""The run: an export parsed, planned and reported; on a real run its episodes are written one at a time."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from memory_of_you.ingest.episodes import EpisodePlan, plan_chat
from memory_of_you.ingest.settings import IngestSettings
from memory_of_you.telegram_export import Chat, Export, load_export


@dataclass(frozen=True, slots=True)
class ChatProgress:
    chat_id: int
    kind: str
    parsed_messages: int
    episodes: int
    episodes_done: int
    episodes_failed: int


@dataclass(frozen=True, slots=True)
class IngestReport:
    chats: tuple[ChatProgress, ...]
    episodes_done: int
    episodes_failed: int
    is_reconciled: bool
    storage_form: str  # "file", "directory" or "none"
    owner_known: bool
    was_dry_run: bool
    # The messages in the episodes marked done; kept out of comparisons and of the repr.
    _done_messages: int = field(compare=False, repr=False)

    def ingested_messages(self) -> int:
        """How many parsed messages sit in episodes marked done."""
        return self._done_messages


async def run_ingest(
    export_dir: Path, settings: IngestSettings, *, dry_run: bool = False
) -> IngestReport:
    """One run over an export: every chat parsed and planned, then on a real run written; a dry run reports and writes nothing."""
    export = load_export(export_dir)
    planned = _plan(export, settings)
    if not dry_run:
        raise NotImplementedError("A real run is built with the graph")
    return _dry_report(export, planned)


def _plan(
    export: Export, settings: IngestSettings
) -> list[tuple[Chat, list[EpisodePlan]]]:
    """Every chat with its planned episodes, in the export's chat order."""
    return [
        (chat, plan_chat(chat, export.messages(chat.id), settings))
        for chat in export.chats
    ]


def _dry_report(
    export: Export, planned: Sequence[tuple[Chat, list[EpisodePlan]]]
) -> IngestReport:
    """What a dry run reports: every chat with its parsed and episode counts, and nothing done or written."""
    return IngestReport(
        chats=tuple(
            ChatProgress(
                chat.id,
                chat.kind.value,
                len(export.messages(chat.id)),
                len(plans),
                0,
                0,
            )
            for chat, plans in planned
        ),
        episodes_done=0,
        episodes_failed=0,
        is_reconciled=False,
        storage_form="none",
        owner_known=export.owner_id is not None,
        was_dry_run=True,
        _done_messages=0,
    )
