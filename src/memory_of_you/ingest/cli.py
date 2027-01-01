"""The command line: `moy-ingest <folder> [--source <id>]`, with its report and its exit code. It prints ids and counts, never a name or a text."""

import argparse
import asyncio
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from pydantic import ValidationError

from memory_of_you.errors import MoyError
from memory_of_you.graph import open_graph
from memory_of_you.guard import prepare_process
from memory_of_you.ingest import (
    KNOWN,
    IngestError,
    IngestReport,
    IngestSettings,
    Source,
    find_source,
    run_ingest,
)
from memory_of_you.ollama import check_ollama
from memory_of_you.telegram_export import ExportError

RECONCILED = 0
FAILED_EPISODES = 1
COULD_NOT_START = 2


def main(argv: Sequence[str] | None = None) -> int:
    """Run one ingest from the command line and return its exit code: 0 when reconciled or a dry run, 1 when episodes failed, and 2 when it could not start."""
    arguments = _parse(argv)
    try:
        settings = IngestSettings()
    except ValidationError as error:
        return _refuse(
            "A setting has a value it cannot take", f"Check {_refused(error)}"
        )
    # The source is found before anything is opened, and a word this build does not
    # know is never printed back.
    source = find_source(arguments.source, KNOWN)
    if source is None:
        known = ", ".join(item.id for item in KNOWN)
        return _refuse("Unknown source", f"The sources this build knows: {known}")
    try:
        if arguments.dry_run:
            report = asyncio.run(
                run_ingest(
                    arguments.folder,
                    settings,
                    dry_run=True,
                    source=source,
                    catch_up=arguments.catch_up,
                )
            )
        else:
            _pre_flight(settings)
            report = asyncio.run(
                _real_run(
                    arguments.folder,
                    settings,
                    arguments.retry_failed,
                    source,
                    arguments.catch_up,
                )
            )
    except (ExportError, MoyError) as error:
        return _refuse(error.message, error.hint)
    print(_report(report))
    return RECONCILED if report.was_dry_run or report.is_reconciled else FAILED_EPISODES


def _pre_flight(settings: IngestSettings) -> None:
    """Ready the process, then make sure Ollama answers and has the models the run will call, before a real run opens anything.

    An Ollama that does not answer, or a model it lacks, stops the run here and is named, so the owner knows what to start or to pull. The vision model of the media step is asked for with the other two, when one is named (carried 2027-01-01 from telegram-media, its Task 13).
    """
    prepare_process(settings)
    models = [settings.llm_model, settings.embedding_model]
    if settings.media_vision_model:
        models.append(settings.media_vision_model)
    status = check_ollama(settings, tuple(models))
    if not status.is_reachable:
        raise IngestError(
            "OLLAMA_UNREACHABLE",
            f"Ollama does not answer at {settings.ollama_url}",
            "Start Ollama, or point MOY_OLLAMA_URL at the computer it runs on",
        )
    if status.missing_models:
        names = ", ".join(status.missing_models)
        pulls = "; ".join(f"ollama pull {name}" for name in status.missing_models)
        raise IngestError("OLLAMA_MODEL_MISSING", f"Ollama is missing {names}", pulls)


def _refuse(message: str, hint: str) -> int:
    """Say on stderr why a run could not start, and return its exit code."""
    print(f"moy-ingest: {message}", file=sys.stderr)
    if hint:
        print(f"Hint: {hint}", file=sys.stderr)
    return COULD_NOT_START


def _refused(error: ValidationError) -> str:
    """The environment variables whose values the settings refused, by name: the values themselves are never printed."""
    prefix = IngestSettings.model_config["env_prefix"]
    return ", ".join(
        f"{prefix}{'.'.join(str(part) for part in failed['loc']).upper()}"
        for failed in error.errors()
    )


def _parse(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """The command's arguments: the folder and the source that reads it, and whether to look without writing or to send failed episodes again."""
    parser = argparse.ArgumentParser(
        prog="moy-ingest",
        description="Import an export into the memory graph, from Telegram Desktop or from another source.",
    )
    parser.add_argument(
        "folder",
        type=Path,
        help="the folder to import: for Telegram, the export folder holding result.json; for another source, the folder that source reads",
    )
    parser.add_argument(
        "--source",
        default="telegram",
        metavar="ID",
        help="the source that reads the folder, by id; telegram when left out",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="plan the export and print its counts, writing nothing; needs no Ollama",
    )
    parser.add_argument(
        "--retry-failed",
        action="store_true",
        help="send the failed episodes again, with their attempt counts reset",
    )
    parser.add_argument(
        "--catch-up",
        action="store_true",
        help="add what the folder holds and the graph does not",
    )
    return parser.parse_args(argv)


async def _real_run(
    folder: Path,
    settings: IngestSettings,
    retry_failed: bool,
    source: Source,
    catch_up: bool = False,
) -> IngestReport:
    """A real run: the graph is opened for it and closed after it."""
    async with open_graph(settings) as graph:
        return await run_ingest(
            folder,
            settings,
            graph=graph,
            retry_failed=retry_failed,
            source=source,
            catch_up=catch_up,
        )


def _report(report: IngestReport) -> str:
    """What a run prints: one row per chat with its id, kind and counts, then the reading's account when it holds something, then what a catch-up adds, then whether every message arrived. Ids and counts alone: never a name or a text."""
    # A chat id is 13 characters at most for the chats Telegram hands out, and a
    # file's id is 15; a longer one only widens its row, the header with it.
    width = max([13, *(len(str(chat.chat_id)) for chat in report.chats)])
    row = f"{{:>{width}}}  {{:<18}}  {{:>8}}  {{:>8}}  {{:>4}}  {{:>6}}"
    lines = [row.format("Chat", "Kind", "Messages", "Episodes", "Done", "Failed")]
    for chat in report.chats:
        lines.append(
            row.format(
                chat.chat_id,
                chat.kind,
                chat.parsed_messages,
                chat.episodes,
                chat.episodes_done,
                chat.episodes_failed,
            )
        )
    lines.extend(_account_lines(report))
    messages = sum(chat.parsed_messages for chat in report.chats)
    if report.media is not None:
        # The last line counts a document's pieces among its messages.
        messages += report.media.pieces
    if report.was_catch_up:
        episodes = sum(chat.episodes for chat in report.chats)
        catch_up = f"Catch-up: {messages} new messages in {episodes} episodes"
        if report.no_longer_in_export:
            catch_up += (
                f"; {report.no_longer_in_export} of them no longer in this export"
            )
        lines.append(catch_up + f"; {report.already_ingested} already in the graph")
    lines.extend(_media_lines(report))
    if report.was_dry_run:
        episodes = sum(chat.episodes for chat in report.chats)
        lines.append(
            f"Dry run: {messages} messages in {episodes} episodes, nothing written"
        )
    elif report.is_reconciled:
        lines.append(
            f"Reconciled: yes, {report.ingested_messages()} messages in {report.episodes_done} episodes"
        )
    else:
        lines.append(
            f"Reconciled: no, {report.ingested_messages()} of {report.export_messages} messages"
        )
    return "\n".join(lines)


def _not_read(counts: Mapping[str, int]) -> str:
    """The `not read` half of a media line, its reasons sorted by name; nothing at all, and the half is left out."""
    if not counts:
        return ""
    total = sum(counts.values())
    reasons = ", ".join(f"{reason} {count}" for reason, count in counts.items())
    return f"; {total} not read: {reasons}"


def _media_lines(report: IngestReport) -> list[str]:
    """The three lines the media step adds, before the last one, each only when its kind is in the export, and counts alone (SPEC-telegram-media.md, Behaviour 16). A dry run says `to read` for `read` and `described`, gives no episodes, and leaves `in the graph` out when it read no journal."""
    media = report.media
    if media is None:
        return []
    dry = report.was_dry_run
    lines: list[str] = []
    if media.documents or media.documents_not_read:
        line = f"Media: {media.documents} documents read"
        if not dry:
            line += (
                f", {media.pieces} pieces in {media.episodes} episodes,"
                f" {media.episodes_done} done, {media.episodes_failed} failed"
            )
        else:
            line += f", {media.pieces} pieces"
        lines.append(line + _not_read(media.documents_not_read))
    if media.voice_notes or media.voice_not_read:
        word = "to read" if dry else "read"
        over = "over the cap" if dry else "cut at the cap"
        line = (
            f"Voice notes: {media.voice_notes} {word}, {media.voice_seconds}"
            f" seconds, {media.voice_cut} {over}"
        )
        lines.append(line + _not_read(media.voice_not_read))
    if media.photos or media.photos_not_read:
        word = "to read" if dry else "described"
        lines.append(
            f"Photos: {media.photos} {word}" + _not_read(media.photos_not_read)
        )
    return lines


def _account_lines(report: IngestReport) -> list[str]:
    """The reading's account, each line only when it holds something; the reasons come in the order the reader gave them, `SKIPPED_REASONS`' order, with no zero count."""
    account = report.account
    characters = account.characters
    lines: list[str] = []
    if account.skipped:
        not_read = sum(count for _, count in account.skipped)
        reasons = ", ".join(f"{reason} {count}" for reason, count in account.skipped)
        # The files read are the ones that gave text: one conversation each.
        lines.append(f"Files: {len(report.chats)} read, {not_read} not read: {reasons}")
    if (
        characters.placed,
        characters.whitespace,
        characters.separators,
    ) != (0, 0, 0) or account.not_placed:
        shown = (
            f"Characters: {characters.placed} placed, {characters.whitespace}"
            f" whitespace, {characters.separators} separators"
        )
        if account.not_placed:
            not_placed = sum(count for _, count in account.not_placed)
            names = ", ".join(f"{name} {count}" for name, count in account.not_placed)
            shown += f", {not_placed} not placed ({names})"
        lines.append(shown)
    if account.parts_not_read:
        parts = sum(count for _, count in account.parts_not_read)
        names = ", ".join(f"{name} {count}" for name, count in account.parts_not_read)
        lines.append(f"Parts not read: {parts} ({names})")
    if account.notes:
        lines.append(f"Parser notes: {account.notes}, counted and not shown")
    return lines
