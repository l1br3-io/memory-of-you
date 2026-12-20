"""Tests for memory_of_you.ingest.runner: one export, parsed, planned and reported; a dry run writes nothing."""

import asyncio
import os
from pathlib import Path

import pytest

from memory_of_you.ingest import (
    ChatProgress,
    IngestReport,
    IngestSettings,
    run_ingest,
)
from memory_of_you.telegram_export import ExportError
from tests.memory_of_you.telegram_export import fixtures

FIRST = 1709628000  # 2024-03-05T06:40:00Z
# A port nothing listens on, so a run that needed Ollama would fail here.
NO_OLLAMA = "http://127.0.0.1:9"


@pytest.fixture(autouse=True)
def no_moy_variables(monkeypatch):
    """No MOY_* variable leaks in from the shell."""
    for name in list(os.environ):
        if name.startswith("MOY_"):
            monkeypatch.delenv(name)


def settings_in(data_dir: Path, **overrides) -> IngestSettings:
    """The ingest settings for a data directory, with `overrides` on top."""
    return IngestSettings(data_dir=data_dir, **overrides)


def burst(count: int, first: int = 1) -> list:
    """`count` messages a minute apart, so they sit in one run."""
    return [
        fixtures.message(number, str(FIRST + number), "Anna", "user7", text="short")
        for number in range(first, first + count)
    ]


def write_export(tmp_path: Path, chats: list, user_id: int | None = 6013) -> Path:
    """A synthetic whole-account export under `tmp_path`, with the owner's block unless `user_id` is None."""
    export_dir = tmp_path / "export"
    fixtures.write_document(
        export_dir, fixtures.whole_account_export(chats, user_id=user_id)
    )
    return export_dir


def dry_run(export_dir: Path, settings: IngestSettings) -> IngestReport:
    """A dry run over an export, awaited to its end."""
    return asyncio.run(run_ingest(export_dir, settings, dry_run=True))


def everything_under(folder: Path) -> list[str]:
    """Every path under a folder, so a run can be shown to have added none."""
    return sorted(str(path.relative_to(folder)) for path in folder.rglob("*"))


def test_a_dry_run_reports_one_chat_progress_per_chat(tmp_path):
    export_dir = write_export(
        tmp_path,
        [
            fixtures.chat(123, fixtures.CHAT_MARKER, "private_supergroup", burst(25)),
            fixtures.chat(-100, "Notes", "public_channel"),
        ],
    )

    report = dry_run(export_dir, settings_in(tmp_path / "data"))

    assert isinstance(report, IngestReport)
    assert report.chats == (
        ChatProgress(123, "private_supergroup", 25, 2, 0, 0),
        ChatProgress(-100, "public_channel", 0, 0, 0, 0),
    )
    assert report.was_dry_run is True
    assert report.owner_known is True
    assert report.storage_form == "none"
    assert (report.episodes_done, report.episodes_failed, report.is_reconciled) == (
        0,
        0,
        False,
    )
    assert report.ingested_messages() == 0


def test_an_export_without_the_owner_s_id_reports_the_owner_as_unknown(tmp_path):
    export_dir = write_export(
        tmp_path, [fixtures.chat(123, None, "private_chat", burst(3))], user_id=None
    )

    report = dry_run(export_dir, settings_in(tmp_path / "data"))

    assert report.owner_known is False


def test_a_dry_run_creates_nothing(tmp_path):
    export_dir = write_export(
        tmp_path,
        [
            fixtures.chat(123, fixtures.CHAT_MARKER, "private_supergroup", burst(25)),
            fixtures.chat(-100, "Notes", "public_channel"),
        ],
    )
    before = everything_under(tmp_path)
    result = export_dir / "result.json"
    stat = result.stat()

    dry_run(export_dir, settings_in(tmp_path / "data"))

    assert everything_under(tmp_path) == before
    assert not (tmp_path / "data").exists()
    assert (result.stat().st_size, result.stat().st_mtime_ns) == (
        stat.st_size,
        stat.st_mtime_ns,
    )


def test_a_dry_run_needs_no_ollama(tmp_path):
    export_dir = write_export(
        tmp_path, [fixtures.chat(123, "Work", "private_supergroup", burst(3))]
    )

    report = dry_run(export_dir, settings_in(tmp_path / "data", ollama_url=NO_OLLAMA))

    assert report.chats == (ChatProgress(123, "private_supergroup", 3, 1, 0, 0),)


@pytest.mark.parametrize(
    ("how", "code"),
    [
        ("a-missing-folder", "EXPORT_NOT_FOUND"),
        ("not-json", "EXPORT_INVALID_JSON"),
        ("no-chat-list", "EXPORT_UNSUPPORTED_LAYOUT"),
    ],
)
def test_an_unreadable_export_raises_the_parser_s_export_error_unchanged(
    tmp_path, how, code
):
    export_dir = tmp_path / "export"
    if how == "not-json":
        fixtures.write_text(export_dir, "{not json")
    elif how == "no-chat-list":
        fixtures.write_document(export_dir, {"personal_information": {"user_id": 6013}})

    with pytest.raises(ExportError) as raised:
        dry_run(export_dir, settings_in(tmp_path / "data"))

    assert type(raised.value) is ExportError
    assert raised.value.code == code
    assert not (tmp_path / "data").exists()
