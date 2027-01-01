"""The run: an export parsed, planned and reported; on a real run its episodes are written one at a time. The media step of a source that carries one runs after the fingerprint and before any plan. A catch-up plans only what the graph does not hold yet, from the journal's coverage alone."""

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING

from memory_of_you.graph import EpisodeInput, Graph, GraphError, GraphHealth
from memory_of_you.ingest.catch_up import split_chat
from memory_of_you.ingest.episodes import EpisodePlan, plan_chat
from memory_of_you.ingest.journal import (
    IngestError,
    Journal,
    open_journal,
    read_journal,
)
from memory_of_you.ingest.settings import IngestSettings
from memory_of_you.ingest.source import Account, Reading, Source
from memory_of_you.ingest.sources import TELEGRAM
from memory_of_you.telegram_export import Export
from memory_of_you.telegram_export.model import Conversation, DocumentConversation

if TYPE_CHECKING:
    from memory_of_you.media.reader import MediaAccount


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
    # The catch-up's four, at their plain-run values when no catch-up was asked for.
    was_catch_up: bool = False
    already_ingested: int = 0  # messages of this export the graph held before the run
    no_longer_in_export: int = 0  # messages the graph holds and this export does not
    export_messages: int = 0  # every message the export holds
    # What the media step did, or None for a source with no step; kept out of
    # comparisons, since a reading may differ between two runs alone.
    media: "MediaAccount | None" = field(compare=False, default=None)

    def ingested_messages(self) -> int:
        """How many parsed messages sit in episodes marked done; in a catch-up, how many messages of this export the graph holds."""
        return self._done_messages


async def run_ingest(
    export_dir: Path,
    settings: IngestSettings,
    *,
    graph: Graph | None = None,
    dry_run: bool = False,
    retry_failed: bool = False,
    source: Source = TELEGRAM,
    catch_up: bool = False,
) -> IngestReport:
    """One run over a folder, read by `source`: every conversation parsed and planned; a dry run reports and writes nothing, a real run writes its episodes one at a time into an open graph and picks up where the last run stopped. The journal is the source's own. Asked with `catch_up=True`, the run plans what the graph does not hold yet, from the journal's coverage alone, and adds it; a source that cannot be caught up, an export or a journal of another account, and a journal that cannot say which messages it holds are refused before anything is recorded or sent."""
    if not dry_run and graph is None:
        raise ValueError("A real run needs an open graph, given to it by its caller")
    reading = source.read(export_dir, settings)
    export = reading.export
    if catch_up:
        return await _catch_up(
            export_dir, reading, settings, graph, dry_run, retry_failed, source
        )
    instance = None if source.instance is None else source.instance(export_dir, export)
    fingerprint = source.fingerprint(export_dir, reading)
    media = None
    covered = None
    if source.media is not None:
        covered = {} if dry_run else _plain_coverage(settings, source.id, instance)
        result = await source.media.read(
            export_dir, reading, settings, covered=covered, read=not dry_run
        )
        reading, media = result.reading, result.account
        export = reading.export
    planned = (
        _plan(export, settings, source)
        if covered is None
        else _planned_by_coverage(export, settings, source, covered)
    )
    if dry_run:
        return _dry_report(export, planned, reading.account, media)
    if covered is None:
        _check_plan(export, planned)
    with open_journal(settings, fingerprint, source.id, instance=instance) as journal:
        _record(journal, export, planned)
        if retry_failed:
            journal.reset_failed()
        await _write(planned, journal, graph, settings.max_attempts)
        return _real_report(
            export, planned, journal, await graph.health(), reading.account, media
        )


def _planned_by_coverage(
    export: Export,
    settings: IngestSettings,
    source: Source,
    covered: Mapping[int, Counter],
) -> list[tuple[Conversation, list[EpisodePlan]]]:
    """Every conversation with the episodes of its new stretches, the documents' among them, each stretch planned from the ordinal it begins at, so its episodes carry the names the rows already have. The plan check holds against the uncovered count of each conversation, before anything is recorded."""
    planned, _, _ = _catch_up_plan(export, settings, source, covered)
    return planned


def _plain_coverage(
    settings: IngestSettings, source_id: str, instance: str | None
) -> dict[int, Counter] | None:
    """What the graph holds, from the journal alone: `{}` when there is none, `None` when a done row holds no ids. `SOURCE_CHANGED` and `LIMITS_CHANGED` are refused here, before the media step, as `EXPORT_CHANGED` is refused by `open_journal` after it (carried 2027-01-01 from telegram-media, its Task 11)."""
    try:
        journal = read_journal(settings, source_id, instance=instance)
    except IngestError as error:
        if error.code in ("CATCH_UP_UNSUPPORTED", "INSTANCE_CHANGED"):
            # A done row without ids, or an account the plain run does not
            # compare: the run cannot know what the graph holds, so it plans
            # whole and reads no medium, and `open_journal` refuses what is
            # its own to refuse after the step.
            return None
        raise
    if journal is None:
        return {}
    try:
        return None if journal.done_without_ids() else journal.covered_ids()
    finally:
        journal.close()


async def _catch_up(
    export_dir: Path,
    reading: Reading,
    settings: IngestSettings,
    graph: Graph | None,
    dry_run: bool,
    retry_failed: bool,
    source: Source,
) -> IngestReport:
    """A catch-up: the source must say which account an export is made from, the journal is opened with it and `catch_up=True`, and each chat is planned from the coverage of the journal alone, its new stretches on their own."""
    export = reading.export
    if source.instance is None:
        raise IngestError(
            "CATCH_UP_UNSUPPORTED",
            f"The {source.label} source cannot be caught up",
            "--catch-up works for Telegram alone today",
        )
    instance = source.instance(export_dir, export)
    if dry_run:
        journal = read_journal(settings, source.id, instance=instance)
        coverage = {} if journal is None else journal.covered_ids()
        reading, media = await _catch_up_media(
            export_dir, reading, settings, source, coverage, False
        )
        export = reading.export
        planned, already, gone = _catch_up_plan(export, settings, source, coverage)
        if journal is not None:
            journal.close()
        return _catch_up_dry_report(
            export, planned, already, gone, reading.account, media
        )
    with open_journal(
        settings,
        source.fingerprint(export_dir, reading),
        source.id,
        instance=instance,
        catch_up=True,
    ) as journal:
        reading, media = await _catch_up_media(
            export_dir, reading, settings, source, journal.covered_ids(), True
        )
        export = reading.export
        planned, already, gone = _catch_up_plan(
            export, settings, source, journal.covered_ids()
        )
        _record(journal, export, planned)
        if retry_failed:
            journal.reset_failed()
        await _write(planned, journal, graph, settings.max_attempts)
        return _catch_up_report(
            export,
            planned,
            journal,
            await graph.health(),
            already,
            gone,
            reading.account,
            media,
        )


async def _catch_up_media(
    export_dir: Path,
    reading: Reading,
    settings: IngestSettings,
    source: Source,
    covered: Mapping[int, Counter],
    read: bool,
) -> tuple[Reading, "MediaAccount | None"]:
    """The step of a catch-up, with the coverage of its journal; a source with none changes nothing."""
    if source.media is None:
        return reading, None
    result = await source.media.read(
        export_dir, reading, settings, covered=covered, read=read
    )
    return result.reading, result.account


def _catch_up_plan(
    export: Export,
    settings: IngestSettings,
    source: Source,
    coverage: dict[int, Counter],
) -> tuple[list[tuple[Conversation, list[EpisodePlan]]], int, int]:
    """Every conversation with the episodes of its new stretches, in the export's order; the messages both sides hold and the ones the graph holds alone, counted. The plan check is against the uncovered count of each chat, before anything is recorded."""
    planned: list[tuple[Conversation, list[EpisodePlan]]] = []
    already = 0
    gone = 0
    for chat in export.chats:
        messages = export.messages(chat.id)
        uncovered = split_chat(messages, coverage.get(chat.id, Counter()))
        already += uncovered.covered_here
        gone += uncovered.gone
        plans = [
            plan
            for run in uncovered.runs
            for plan in _stretch_plans(chat, run, settings, source)
        ]
        held = sum(plan.message_count for plan in plans)
        expected = len(messages) - uncovered.covered_here
        if held != expected:
            raise IngestError(
                "PLAN_UNRECONCILED",
                "The plan does not account for every parsed message",
                f"Chat {chat.id}: the plan holds {held} of {expected} messages",
            )
        planned.append((chat, plans))
    return planned, already, gone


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


def _stretch_plans(
    chat: Conversation, run, settings: IngestSettings, source: Source
) -> list[EpisodePlan]:
    """One stretch of uncovered messages planned on its own, beginning at its start in the chat's stream. Telegram is asked for as before, with no source, which is Telegram's own."""
    return (
        plan_chat(chat, run.messages, settings, start=run.start)
        if source is TELEGRAM
        else plan_chat(chat, run.messages, settings, source, start=run.start)
    )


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
    """Every planned episode brought into the journal, which leaves an episode it already holds as it was; then every conversation's row, whose episodes are its rows in the journal, a resumed run's among them. A document's conversation takes no row in the chats."""
    for chat, plans in planned:
        journal.record_episodes(plans)
        if isinstance(chat, DocumentConversation):
            continue
        journal.record_chat(
            chat, len(export.messages(chat.id)), journal.episodes_of(chat.id)
        )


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
    media: "MediaAccount | None",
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
            if not isinstance(chat, DocumentConversation)
        ),
        episodes_done=0,
        episodes_failed=0,
        is_reconciled=False,
        storage_form="none",
        owner_known=export.owner_id is not None,
        was_dry_run=True,
        account=account,
        _done_messages=0,
        export_messages=export.message_count(),
        media=media,
    )


def _catch_up_dry_report(
    export: Export,
    planned: Sequence[tuple[Conversation, list[EpisodePlan]]],
    already: int,
    gone: int,
    account: Account,
    media: "MediaAccount | None",
) -> IngestReport:
    """What a dry catch-up reports: every chat with its new messages and this run's episodes, and nothing done, written or read back."""
    return IngestReport(
        chats=tuple(
            ChatProgress(
                chat.id,
                str(chat.kind),
                sum(plan.message_count for plan in plans),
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
        was_catch_up=True,
        already_ingested=already,
        no_longer_in_export=gone,
        export_messages=export.message_count(),
        account=account,
        media=media,
    )


def _real_report(
    export: Export,
    planned: Sequence[tuple[Conversation, list[EpisodePlan]]],
    journal: Journal,
    health: GraphHealth,
    account: Account,
    media: "MediaAccount | None",
) -> IngestReport:
    """What a real run reports, read from the journal: each chat's done and failed episodes, and whether every parsed message sits in a done episode."""
    done_messages = journal.done_messages()
    ingested = sum(done_messages.values())
    chats: list[ChatProgress] = []
    reconciled = ingested == export.message_count()
    documents = 0
    done_documents = failed_documents = 0
    for chat, plans in planned:
        parsed = len(export.messages(chat.id))
        done, failed = journal.counts(chat.id)
        reconciled = reconciled and done_messages.get(chat.id, 0) == parsed
        if isinstance(chat, DocumentConversation):
            # No row in the table: the Media line sums the documents' episodes.
            documents += journal.episodes_of(chat.id)
            done_documents += done
            failed_documents += failed
            continue
        chats.append(
            ChatProgress(
                chat.id,
                str(chat.kind),
                parsed,
                journal.episodes_of(chat.id),
                done,
                failed,
            )
        )
    if media is not None:
        media = replace(
            media,
            episodes=documents,
            episodes_done=done_documents,
            episodes_failed=failed_documents,
        )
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
        export_messages=export.message_count(),
        media=media,
    )


def _catch_up_report(
    export: Export,
    planned: Sequence[tuple[Conversation, list[EpisodePlan]]],
    journal: Journal,
    health: GraphHealth,
    already: int,
    gone: int,
    account: Account,
    media: "MediaAccount | None",
) -> IngestReport:
    """What a real catch-up reports, read from the journal: each chat's new messages and the episodes planned for them, with their done and failed among this run's plan alone; the last line's counts over old and new episodes of this export's chats."""
    states = journal.states()
    coverage = journal.covered_ids()
    chats: list[ChatProgress] = []
    covered_total = 0
    for chat, plans in planned:
        messages = export.messages(chat.id)
        held = coverage.get(chat.id, Counter())
        counts = Counter(message.id for message in messages)
        covered_total += sum(
            min(number, held.get(id_, 0)) for id_, number in counts.items()
        )
        done = failed = 0
        for plan in plans:
            status, _ = states[plan.uuid]
            if status == "done":
                done += 1
            elif status == "failed":
                failed += 1
        chats.append(
            ChatProgress(
                chat.id,
                str(chat.kind),
                sum(plan.message_count for plan in plans),
                len(plans),
                done,
                failed,
            )
        )
    return IngestReport(
        chats=tuple(chats),
        # The done episodes of this export's chats, old and new, which the last
        # line prints; the rows above count this run's plan alone.
        episodes_done=journal.done_episodes([chat.id for chat in export.chats]),
        episodes_failed=sum(progress.episodes_failed for progress in chats),
        is_reconciled=covered_total == export.message_count(),
        storage_form=health.storage_form,
        owner_known=export.owner_id is not None,
        was_dry_run=False,
        _done_messages=covered_total,
        was_catch_up=True,
        already_ingested=already,
        no_longer_in_export=gone,
        export_messages=export.message_count(),
        account=account,
        media=media,
    )
