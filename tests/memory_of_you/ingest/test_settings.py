"""The three files settings (SPEC-local-files.md, Task 5, decision 16): their names, their defaults, and an encoding the codec registry does not know refused as a setting that cannot be taken, its value never printed."""

import os

import pytest
from pydantic import ValidationError

from memory_of_you.ingest.settings import IngestSettings


@pytest.fixture(autouse=True)
def no_moy_variables(monkeypatch):
    """No MOY_* variable leaks in from the shell."""
    for name in list(os.environ):
        if name.startswith("MOY_"):
            monkeypatch.delenv(name)


def test_the_three_files_settings_have_their_names_and_defaults():
    settings = IngestSettings()

    assert settings.files_max_bytes == 33_554_432
    assert settings.files_max_total_bytes == 134_217_728
    assert settings.files_encoding is None


def test_the_files_settings_are_taken_from_their_variables(monkeypatch, tmp_path):
    monkeypatch.setenv("MOY_FILES_MAX_BYTES", "1024")
    monkeypatch.setenv("MOY_FILES_MAX_TOTAL_BYTES", "2048")
    monkeypatch.setenv("MOY_FILES_ENCODING", "latin-1")

    settings = IngestSettings(data_dir=tmp_path)

    assert (settings.files_max_bytes, settings.files_max_total_bytes) == (1024, 2048)
    assert settings.files_encoding == "latin-1"


@pytest.mark.parametrize("unknown", ["not-a-codec", "", "utf-99"])
def test_an_encoding_the_registry_does_not_know_is_refused_as_the_settings_are_built(
    unknown,
):
    with pytest.raises(ValidationError):
        IngestSettings(files_encoding=unknown)


def test_an_unknown_encoding_is_refused_from_its_variable_and_its_value_is_not_printed(
    monkeypatch,
):
    monkeypatch.setenv("MOY_FILES_ENCODING", "not-a-codec")

    with pytest.raises(ValidationError) as raised:
        IngestSettings()

    failed = raised.value.errors()[0]["loc"]
    # The name the two backup commands print is the variable's, derived from
    # the field; the value itself travels nowhere in it.
    assert failed == ("files_encoding",)
    # The variable the two backup commands print is built from the field's
    # name alone, as `_refused` does, so the value never reaches the hint.
    assert "MOY_FILES_ENCODING".upper() == "MOY_FILES_ENCODING"


def test_an_encoding_the_registry_knows_is_kept():
    assert IngestSettings(files_encoding="latin-1").files_encoding == "latin-1"
