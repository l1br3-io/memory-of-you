"""The run: an export parsed, planned and reported; on a real run its episodes are written one at a time."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from memory_of_you.graph import EpisodeInput, Graph, GraphError, GraphHealth
from memory_of_you.ingest.episodes import EpisodePlan, plan_chat
from memory_of_you.ingest.journal import IngestError, Journal, open_journal
from memory_of_you.ingest.settings import IngestSettings
from memory_of_you.ingest.source import Account, Source
from memory_of_you.ingest.sources import TELEGRAM
from memory_of_you.telegram_export import Export
from memory_of_you.telegram_export.model import Conversation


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
    # What the reading did not place; Telegram's is empty, and prints nothing.
    account: Account = field(default_factory=Account)
    # The messages in the episodes marked done; kept out of comparisons and of the repr.
    _done_messages: int = field(compare=False, repr=False, default=0)

    def ingested_messages(self) -> int:
        """How many parsed messages sit in episodes marked done."""
        return self._done_messages


async def run_ingest(
    export_dir: Path,
    settings: IngestSettings,
    *,
    graph: Graph | None = None,
    dry_run: bool = False,
    retry_failed: bool = False,
    source: Source = TELEGRAM,
) -> IngestReport:
    """One run over a folder, read by `source`: every conversation parsed and planned; a dry run reports and writes nothing, a real run writes its episodes one at a time into an open graph and picks up where the last run stopped. The journal is the source's own."""
    if not dry_run and graph is None:
        raise ValueError("A real run needs an open graph, given to it by its caller")
    reading = source.read(export_dir, settings)
    export = reading.export
    planned = _plan(export, settings, source)
    if dry_run:
        return _dry_report(export, planned, reading.account)
    _check_plan(export, planned)
    with open_journal(
        settings, source.fingerprint(export_dir, reading), source.id
    ) as journal:
        _record(journal, export, planned)
        if retry_failed:
            journal.reset_failed()
        await _write(planned, journal, graph, settings.max_attempts)
        return _real_report(
            export, planned, journal, await graph.health(), reading.account
        )


def _plan(
    export: Export, settings: IngestSettings, source: Source
) -> list[tuple[Conversation, list[EpisodePlan]]]:
    """Every conversation with its planned episodes, in the export's order. Telegram is asked for as before, with no source, which is Telegram's own."""
    planned = []
    for chat in export.chats:
        messages = export.messages(chat.id)
        plans = (
            plan_chat(chat, messages, settings)
            if source is TELEGRAM
            else plan_chat(chat, messages, settings, source)
        )
        planned.append((chat, plans))
    return planned


def _check_plan(
    export: Export, planned: Sequence[tuple[Conversation, list[EpisodePlan]]]
) -> None:
    """Refuse a plan that does not hold every message parsed from its chat, before anything is written."""
    for chat, plans in planned:
        parsed = len(export.messages(chat.id))
        held = sum(plan.message_count for plan in plans)
        if held != parsed:
            raise IngestError(
                "PLAN_UNRECONCILED",
                "The plan does not account for every parsed message",
                f"Chat {chat.id}: the plan holds {held} of {parsed} messages",
            )


def _record(
    journal: Journal,
    export: Export,
    planned: Sequence[tuple[Conversation, list[EpisodePlan]]],
) -> None:
    """Every chat and every planned episode brought into the journal, which leaves an episode it already holds as it was."""
    for chat, plans in planned:
        journal.record_chat(chat, len(export.messages(chat.id)), len(plans))
        journal.record_episodes(plans)


async def _write(
    planned: Sequence[tuple[Conversation, list[EpisodePlan]]],
    journal: Journal,
    graph: Graph,
    max_attempts: int,
) -> None:
    """Every planned episode that is neither done nor out of attempts, sent one at a time in chat order: each marked done once the graph has taken it, and marked failed when the graph refuses it, which does not stop the run."""
    states = journal.states()
    for _, plans in planned:
        for plan in plans:
            status, attempts = states[plan.uuid]
            if status == "done" or (status == "failed" and attempts >= max_attempts):
                continue
            try:
                await graph.add_episode(_episode(plan))
            except GraphError as error:
                journal.mark_failed(plan.uuid, error.code)
            else:
                journal.mark_done(plan.uuid)


def _episode(plan: EpisodePlan) -> EpisodeInput:
    return EpisodeInput(
        plan.uuid,
        plan.name,
        plan.body,
        plan.source_description,
        plan.reference_time,
        form=plan.form,
    )


def _dry_report(
    export: Export,
    planned: Sequence[tuple[Conversation, list[EpisodePlan]]],
    account: Account,
) -> IngestReport:
    """What a dry run reports: every chat with its parsed and episode counts, the reading's account, and nothing done or written."""
    return IngestReport(
        chats=tuple(
            ChatProgress(
                chat.id,
                str(chat.kind),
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
        account=account,
        _done_messages=0,
    )


def _real_report(
    export: Export,
    planned: Sequence[tuple[Conversation, list[EpisodePlan]]],
    journal: Journal,
    health: GraphHealth,
    account: Account,
) -> IngestReport:
    """What a real run reports, read from the journal: each chat's done and failed episodes, and whether every parsed message sits in a done episode."""
    done_messages = journal.done_messages()
    ingested = sum(done_messages.values())
    chats: list[ChatProgress] = []
    reconciled = ingested == export.message_count()
    for chat, plans in planned:
        parsed = len(export.messages(chat.id))
        done, failed = journal.counts(chat.id)
        chats.append(
            ChatProgress(chat.id, str(chat.kind), parsed, len(plans), done, failed)
        )
        reconciled = reconciled and done_messages.get(chat.id, 0) == parsed
    return IngestReport(
        chats=tuple(chats),
        episodes_done=sum(progress.episodes_done for progress in chats),
        episodes_failed=sum(progress.episodes_failed for progress in chats),
        is_reconciled=reconciled,
        storage_form=health.storage_form,
        owner_known=export.owner_id is not None,
        was_dry_run=False,
        account=account,
        _done_messages=ingested,
    )
