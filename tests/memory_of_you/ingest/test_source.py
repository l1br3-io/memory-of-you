"""The leaf the type a source is lives on (SPEC-local-files.md, Tasks 2 and 3): `ingest/source.py` imports neither the registry that holds the sources nor the package of a real source, so a real source can import the type without a cycle; a source has a form, and reads into a reading."""

import ast
from pathlib import Path

import pytest

import memory_of_you
from memory_of_you.ingest.source import Account, Characters, Reading, Source
from memory_of_you.telegram_export import Export
from tests.memory_of_you.fakes.source import read_sample, sample_fingerprint

# The package as it is imported, so the walk covers the code that runs.
PACKAGE = Path(memory_of_you.__file__).resolve().parent
SOURCE = PACKAGE / "ingest" / "source.py"
# The registry, and the real source package this module adds; a real source
# imports the type, never the other way round.
FORBIDDEN = ("memory_of_you.ingest.sources", "memory_of_you.files")


def source(**overrides) -> Source:
    """A source of the leaf's own, with overrides as asked."""
    defaults = {"id": "sample", "label": "Sample", "title": "Sample thread"}
    return Source(
        **{**defaults, "read": read_sample, "fingerprint": sample_fingerprint},
        **overrides,
    )


def imports_module(path: Path, module: str) -> bool:
    """Whether the file imports `module`, by either import form.

    A comment or a docstring that names it does not count.
    """
    for node in ast.walk(
        ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    ):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [] if node.level else [node.module or ""]
        else:
            continue
        if any(name == module or name.startswith(module + ".") for name in names):
            return True
    return False


def test_the_type_leaf_imports_neither_the_registry_nor_a_real_source():
    # The walk is over a file that exists, so a missing leaf fails here and not
    # as a read error.
    assert SOURCE.exists()
    for module in FORBIDDEN:
        assert imports_module(SOURCE, module) is False, module


def test_a_planted_import_is_found_by_any_form(tmp_path):
    plain = tmp_path / "plain.py"
    plain.write_text("import memory_of_you.ingest.sources\n")
    member = tmp_path / "member.py"
    member.write_text("from memory_of_you.ingest.sources import Source\n")
    nested = tmp_path / "nested.py"
    nested.write_text("from memory_of_you.files import folder\n")
    clean = tmp_path / "clean.py"
    clean.write_text(
        '"""memory_of_you.ingest.sources is never imported here."""\n'
        "# from memory_of_you.ingest.sources import Source\n"
        "from memory_of_you.ingest.settings import IngestSettings\n"
    )

    assert imports_module(plain, "memory_of_you.ingest.sources")
    assert imports_module(member, "memory_of_you.ingest.sources")
    assert imports_module(nested, "memory_of_you.files")
    assert imports_module(clean, "memory_of_you.ingest.sources") is False


# ---- The form a source has (Task 3) ----


def test_a_source_is_a_conversation_unless_it_says_otherwise():
    assert source().form == "conversation"
    assert source(form="document").form == "document"


@pytest.mark.parametrize(
    "bad",
    ["Document", "texts", "", "conversation ", None],
    ids=["a-capital", "another-word", "empty", "a-trailing-space", "nothing"],
)
def test_a_form_the_build_does_not_know_is_refused_as_the_source_is_built(bad):
    with pytest.raises(ValueError):
        source(form=bad)


# ---- What a reading holds (Task 3) ----


def test_characters_count_every_character_once_in_three_ways():
    counted = Characters(placed=12, whitespace=3, separators=2)

    assert (counted.placed, counted.whitespace, counted.separators) == (12, 3, 2)


def test_an_account_with_nothing_in_it_is_empty():
    assert Account() == Account(
        skipped=(),
        characters=Characters(),
        not_placed=(),
        parts_not_read=(),
        notes=0,
    )


def test_a_reading_holds_the_stream_the_account_and_what_it_was_read_with():
    export = Export.of(None, [], {})
    account = Account()
    reading = Reading(export, account, ("1", "", ""))

    assert (reading.export, reading.account, reading.read_with) == (
        export,
        account,
        ("1", "", ""),
    )
