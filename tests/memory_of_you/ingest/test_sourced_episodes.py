"""Tests for the episode of a source other than Telegram: the `s=` marker on every line, the titled header, and Telegram's episode unchanged (SPEC-sources.md, Behaviour 3 to 6)."""

import pytest

from memory_of_you.telegram_export import ChatKind

# ---- Premise 5: str() of a kind is what .value gave ----


@pytest.mark.parametrize("member", list(ChatKind), ids=lambda member: member.value)
def test_premise_str_of_a_kind_is_what_its_value_gives(member):
    assert str(member) == member.value
