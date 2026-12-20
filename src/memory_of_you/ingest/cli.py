"""The command line: `moy-ingest <folder>`, with its report and its exit code. It prints ids and counts, never a name or a text."""

import argparse
import asyncio
import sys
from collections.abc import Sequence
from pathlib import Path

from memory_of_you.graph import open_graph
from memory_of_you.ingest import IngestReport, IngestSettings, run_ingest
from memory_of_you.ingest.journal import IngestError
from memory_of_you.telegram_export import ExportError

RECONCILED = 0
FAILED_EPISODES = 1
COULD_NOT_START = 2
# A chat id is 13 characters at most for the chats Telegram hands out, and a kind 18; a longer one only widens its row.
ROW = "{:>13}  {:<18}  {:>8}  {:>8}  {:>4}  {:>6}"


def main(argv: Sequence[str] | None = None) -> int:
    """Run one ingest from the command line and return its exit code: 0 when reconciled or a dry run, 1 when episodes failed, and 2 when it could not start."""
    arguments = _parse(argv)
    settings = IngestSettings()
    try:
        if arguments.dry_run:
            report = asyncio.run(run_ingest(arguments.folder, settings, dry_run=True))
        else:
            report = asyncio.run(
                _real_run(arguments.folder, settings, arguments.retry_failed)
            )
    except (ExportError, IngestError) as error:
        print(f"moy-ingest: {error.message}", file=sys.stderr)
        if error.hint:
            print(f"Hint: {error.hint}", file=sys.stderr)
        return COULD_NOT_START
    print(_report(report))
    return RECONCILED if report.was_dry_run or report.is_reconciled else FAILED_EPISODES


def _parse(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """The command's arguments: the export folder, and whether to look without writing or to send failed episodes again."""
    parser = argparse.ArgumentParser(
        prog="moy-ingest",
        description="Import a Telegram Desktop export into the memory graph.",
    )
    parser.add_argument(
        "folder", type=Path, help="the export folder, the one holding result.json"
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
    return parser.parse_args(argv)


async def _real_run(
    folder: Path, settings: IngestSettings, retry_failed: bool
) -> IngestReport:
    """A real run: the graph is opened for it and closed after it."""
    async with open_graph(settings) as graph:
        return await run_ingest(
            folder, settings, graph=graph, retry_failed=retry_failed
        )


def _report(report: IngestReport) -> str:
    """What a run prints: one row per chat with its id, kind and counts, then whether every message arrived."""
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
            f"Reconciled: no, {report.ingested_messages()} of {messages} messages"
        )
    return "\n".join(lines)
