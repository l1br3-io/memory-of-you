"""The report of a run whose reading carries an account (SPEC-local-files.md, Task 4): the account's lines before the report's last line, only what holds something, and the row widened for a file's id. The run of the files source itself is Task 10."""

import pytest

from memory_of_you.ingest.cli import _report
from memory_of_you.ingest.runner import ChatProgress, IngestReport
from memory_of_you.ingest.source import Account, Characters

ROW = "         Chat  Kind                Messages  Episodes  Done  Failed"


def report(**overrides) -> IngestReport:
    """A reconciled Telegram-shaped report, with overrides as asked."""
    defaults = {
        "chats": (ChatProgress(123, "private_chat", 2, 1, 1, 0),),
        "episodes_done": 1,
        "episodes_failed": 0,
        "is_reconciled": True,
        "storage_form": "file",
        "owner_known": True,
        "was_dry_run": False,
        "_done_messages": 2,
    }
    return IngestReport(**{**defaults, **overrides})


# ---- The account's lines ----


def test_an_empty_account_prints_nothing_more():
    assert _report(report()).splitlines() == [
        ROW,
        "          123  private_chat               2         1     1       0",
        "Reconciled: yes, 2 messages in 1 episodes",
    ]


def test_an_account_that_holds_something_prints_all_four_lines_before_the_last():
    account = Account(
        skipped=(("hidden", 5),),
        characters=Characters(placed=1234567, whitespace=89012, separators=456),
        not_placed=(("deleted text", 200),),
        parts_not_read=(("header", 3),),
        notes=12,
    )

    lines = _report(report(account=account)).splitlines()

    assert lines[-1] == "Reconciled: yes, 2 messages in 1 episodes"
    assert lines[-5:] == [
        "Files: 1 read, 5 not read: hidden 5",
        (
            "Characters: 1234567 placed, 89012 whitespace, 456 separators,"
            " 200 not placed (deleted text 200)"
        ),
        "Parts not read: 3 (header 3)",
        "Parser notes: 12, counted and not shown",
        "Reconciled: yes, 2 messages in 1 episodes",
    ]


@pytest.mark.parametrize(
    "account,expected",
    [
        (
            Account(skipped=(("link", 2),), characters=Characters()),
            ["Files: 1 read, 2 not read: link 2"],
        ),
        (
            Account(characters=Characters(placed=10, whitespace=2, separators=1)),
            ["Characters: 10 placed, 2 whitespace, 1 separators"],
        ),
        (
            Account(characters=Characters(), not_placed=(("field code", 30),)),
            [
                "Characters: 0 placed, 0 whitespace, 0 separators, 30 not placed (field code 30)"
            ],
        ),
        (
            Account(parts_not_read=(("comments", 1),), notes=0),
            ["Parts not read: 1 (comments 1)"],
        ),
        (Account(notes=7), ["Parser notes: 7, counted and not shown"]),
    ],
    ids=[
        "only-skipped",
        "characters-with-nothing-not-placed",
        "only-not-placed",
        "only-parts",
        "only-notes",
    ],
)
def test_only_what_holds_something_prints(account, expected):
    lines = _report(report(account=account)).splitlines()

    assert lines[2:-1] == expected


def test_a_dry_run_prints_the_account_before_its_own_last_line():
    account = Account(skipped=(("unknown kind", 3),))
    dry = report(
        was_dry_run=True,
        is_reconciled=False,
        account=account,
    )

    assert _report(dry).splitlines()[-2:] == [
        "Files: 1 read, 3 not read: unknown kind 3",
        "Dry run: 2 messages in 1 episodes, nothing written",
    ]


# ---- The row widens for a file's id ----


def test_a_row_is_thirteen_wide_while_an_id_fits():
    assert _report(report()).splitlines()[0] == ROW


def test_a_row_widens_to_the_longest_id_with_its_header():
    widened = report(chats=(ChatProgress(283194772910700, "text", 2, 1, 1, 0),))

    lines = _report(widened).splitlines()
    assert lines[0] == (
        "           Chat  Kind                Messages  Episodes  Done  Failed"
    )
    assert lines[1] == (
        "283194772910700  text                       2         1     1       0"
    )
