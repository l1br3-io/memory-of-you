"""The command line: `moy-ingest <folder> [--source <id>]`, with its report and its exit code. It prints ids and counts, never a name or a text."""

import argparse
import asyncio
import sys
from collections.abc import Sequence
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
# A chat id is 13 characters at most for the chats Telegram hands out, and a kind 18; a longer one only widens its row.
ROW = "{:>13}  {:<18}  {:>8}  {:>8}  {:>4}  {:>6}"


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
    """Ready the process, then make sure Ollama answers and has both models, before a real run opens anything.

    An Ollama that does not answer, or a model it lacks, stops the run here and is named, so the owner knows what to start or to pull.
    """
    prepare_process(settings)
    status = check_ollama(settings, (settings.llm_model, settings.embedding_model))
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
    """What a run prints: one row per chat with its id, kind and counts, then what a catch-up adds, then whether every message arrived. Ids and counts alone: never a name or a text."""
    lines = [ROW.format("Chat", "Kind", "Messages", "Episodes", "Done", "Failed")]
    for chat in report.chats:
        lines.append(
            ROW.format(
                chat.chat_id,
                chat.kind,
                chat.parsed_messages,
                chat.episodes,
                chat.episodes_done,
                chat.episodes_failed,
            )
        )
    messages = sum(chat.parsed_messages for chat in report.chats)
    if report.was_catch_up:
        episodes = sum(chat.episodes for chat in report.chats)
        catch_up = f"Catch-up: {messages} new messages in {episodes} episodes"
        if report.no_longer_in_export:
            catch_up += (
                f"; {report.no_longer_in_export} of them no longer in this export"
            )
        lines.append(catch_up + f"; {report.already_ingested} already in the graph")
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
