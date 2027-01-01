"""The manifest of a backup, read as data and never as an instruction: the shape, then every path, then every file, each refusal before anything is written. Every test works on directories it made itself."""

import hashlib
import json
import os
from pathlib import Path

import pytest

from memory_of_you.backup.cli import restore
from memory_of_you.backup.manifest import (
    MANIFEST_NAME,
    BackupError,
    checked_files,
    read_manifest,
)

VERSIONS = {
    "memory-of-you": "0.1.0",
    "relate-db": "1.0.1",
    "graphiti-core": "1.0.1",
    "python": "3.12.3",
}
FILE_BYTES = b"the only file"


def a_backup(tmp_path: Path, **edits) -> tuple[Path, dict]:
    """A backup directory a restore would accept: one file, its manifest, both true.

    The `edits` reach into the manifest before it is written, so a test can
    plant one wrong thing at a time.
    """
    backup = tmp_path / "backup"
    backup.mkdir(parents=True, exist_ok=True)
    (backup / "graph.rl").write_bytes(FILE_BYTES)
    manifest = {
        "format": 1,
        "made": "2026-12-27T13:48:00.123456+00:00",
        "versions": dict(VERSIONS),
        "episodes": 3,
        "graph": "graph.rl",
        "journal": None,
        "journals": [],
        "files": [
            {
                "path": "graph.rl",
                "bytes": len(FILE_BYTES),
                "sha256": hashlib.sha256(FILE_BYTES).hexdigest(),
            }
        ],
    }
    manifest.update(edits)
    (backup / MANIFEST_NAME).write_text(json.dumps(manifest), encoding="utf-8")
    return backup, manifest


def read(backup: Path) -> tuple[dict, list]:
    """What `read_manifest` and `checked_files` hand back, together."""
    manifest = read_manifest(backup)
    return manifest, checked_files(backup, manifest)


def refused(backup: Path) -> BackupError:
    with pytest.raises(BackupError) as caught:
        read(backup)
    return caught.value


def test_the_manifest_of_a_backup_reads_back_with_its_files(tmp_path):
    backup, manifest = a_backup(tmp_path)

    read_back, files = read(backup)

    assert read_back == manifest
    assert [(row.path, row.bytes, row.sha256) for row in files] == [
        ("graph.rl", len(FILE_BYTES), hashlib.sha256(FILE_BYTES).hexdigest())
    ]


def test_a_manifest_that_is_not_there_is_refused(tmp_path):
    backup, _ = a_backup(tmp_path)
    (backup / MANIFEST_NAME).unlink()

    error = refused(backup)

    assert error.code == "RESTORE_MANIFEST"


@pytest.mark.parametrize(
    "text",
    [
        "not json at all",
        "[]",  # JSON, but not the object the shape names
        json.dumps({"format": 1}),  # missing keys
        json.dumps(
            {
                "format": 1,
                "made": "2026-12-27T13:48:00+00:00",
                "versions": {},
                "episodes": 3,
                "graph": None,
                "journal": None,
                "files": [],
            }
        ),  # versions without the four names
        json.dumps(
            {
                "format": 1,
                "made": 3,
                "versions": VERSIONS,
                "episodes": 3,
                "graph": None,
                "journal": None,
                "files": [],
            }
        ),  # made is not a moment's text
        json.dumps(
            {
                "format": 1,
                "made": "2026-12-27T13:48:00+00:00",
                "versions": VERSIONS,
                "episodes": 3,
                "graph": None,
                "journal": None,
                "files": [{"path": "graph.rl", "bytes": "five", "sha256": "0" * 64}],
            }
        ),  # a file's size is not a count
        json.dumps(
            {
                "format": 1,
                "made": "2026-12-27T13:48:00+00:00",
                "versions": VERSIONS,
                "episodes": 3,
                "graph": None,
                "journal": None,
                "files": [{"path": "graph.rl", "bytes": 1, "sha256": "ABCD"}],
            }
        ),  # a file's digest is not 64 lowercase hex characters
    ],
)
def test_a_manifest_that_is_not_the_shape_is_refused(tmp_path, text):
    backup, _ = a_backup(tmp_path)
    (backup / MANIFEST_NAME).write_text(text, encoding="utf-8")

    error = refused(backup)

    assert error.code == "RESTORE_MANIFEST"


def test_a_manifest_of_another_format_is_refused(tmp_path):
    backup, _ = a_backup(tmp_path, format=2)

    error = refused(backup)

    assert error.code == "RESTORE_MANIFEST"
    assert "2" in error.message and "1" in error.message


def test_a_number_too_long_for_the_parser_is_refused_as_not_json(tmp_path, capsys):
    """The first test of the area (P7b): the parser's own limit is a refusal, not a traceback."""
    backup, _ = a_backup(tmp_path)
    text = (backup / MANIFEST_NAME).read_text(encoding="utf-8")
    (backup / MANIFEST_NAME).write_text(
        text.replace('"episodes": 3', '"episodes": ' + "1" * 5000),
        encoding="utf-8",
    )

    assert restore([str(backup), str(tmp_path / "into")]) == 2

    assert "The manifest is not JSON" in capsys.readouterr().err
    assert not (tmp_path / "into").exists()


def test_a_nest_too_deep_for_the_parser_is_refused_as_not_json(tmp_path):
    """P7d: two hundred thousand levels deep."""
    backup, _ = a_backup(tmp_path)
    (backup / MANIFEST_NAME).write_text("[" * 200000 + "]" * 200000, encoding="utf-8")

    error = refused(backup)

    assert error.code == "RESTORE_MANIFEST"
    assert error.message == "The manifest is not JSON"


def test_a_graph_that_is_null_is_refused_where_a_journal_may_be(tmp_path):
    """P7e: a backup always has a graph; a journal is optional."""
    error = refused(a_backup(tmp_path, graph=None)[0])

    assert error.code == "RESTORE_MANIFEST"
    assert "is not what the Contract's shape names" in error.message

    read_back, _ = read(a_backup(tmp_path, journal=None)[0])
    assert read_back["journal"] is None


@pytest.mark.parametrize("field", ["format", "episodes"])
@pytest.mark.parametrize("value", [True, -1])
def test_a_count_that_is_a_boolean_or_below_zero_is_refused(tmp_path, field, value):
    """P7f: `true` read as 1, and a count below zero. The message that quotes a format is reached by an int alone."""
    error = refused(a_backup(tmp_path, **{field: value})[0])

    assert error.code == "RESTORE_MANIFEST"
    assert "is not what the Contract's shape names" in error.message


@pytest.mark.parametrize(
    "files",
    [
        [{"path": "/etc/passwd", "bytes": 1, "sha256": "0" * 64}],
        [{"path": "sub/../graph.rl", "bytes": 1, "sha256": "0" * 64}],
        [{"path": "sub//file", "bytes": 1, "sha256": "0" * 64}],
        [
            {"path": "graph.rl", "bytes": 1, "sha256": "0" * 64},
            {"path": "graph.rl", "bytes": 1, "sha256": "0" * 64},
        ],
        [{"path": "manifest.json", "bytes": 1, "sha256": "0" * 64}],
    ],
)
def test_a_path_that_breaks_its_rules_is_refused(tmp_path, files):
    backup, _ = a_backup(tmp_path, files=files)

    error = refused(backup)

    assert error.code == "RESTORE_FILE"


def test_a_graph_or_journal_the_files_do_not_name_is_refused(tmp_path):
    backup, _ = a_backup(tmp_path, graph="missing.rl")
    assert refused(backup).code == "RESTORE_MANIFEST"

    backup, _ = a_backup(tmp_path, journal="missing.db")
    assert refused(backup).code == "RESTORE_MANIFEST"


def test_a_file_the_backup_does_not_hold_is_refused(tmp_path):
    backup, _ = a_backup(tmp_path)
    (backup / "graph.rl").unlink()

    error = refused(backup)

    assert error.code == "RESTORE_FILE"
    assert "graph.rl" in error.message


def test_a_file_of_the_wrong_size_is_refused(tmp_path):
    backup, _ = a_backup(tmp_path)
    (backup / "graph.rl").write_bytes(FILE_BYTES + b" grown")

    assert refused(backup).code == "RESTORE_FILE"


def test_a_file_of_the_wrong_digest_is_refused(tmp_path):
    backup, _ = a_backup(tmp_path)
    (backup / "graph.rl").write_bytes(b"the only filE")

    assert refused(backup).code == "RESTORE_FILE"


def test_a_link_in_the_backup_is_refused_in_place_of_the_file(tmp_path):
    backup, _ = a_backup(tmp_path)
    (backup / "graph.rl").unlink()
    os.symlink(tmp_path / "outside", backup / "graph.rl")

    error = refused(backup)

    assert error.code == "RESTORE_FILE"
    assert not (tmp_path / "into").exists()


def test_a_manifest_without_the_journals_key_is_read_as_none_and_restores_as_before(
    tmp_path,
):
    """A manifest written before Task 9 has no `journals` key: it is read as `[]` and restores as before."""
    backup, _ = a_backup(tmp_path)
    written = json.loads((backup / MANIFEST_NAME).read_text(encoding="utf-8"))
    del written["journals"]
    (backup / MANIFEST_NAME).write_text(json.dumps(written), encoding="utf-8")

    read_back, _ = read(backup)

    assert read_back["journals"] == []


def test_a_manifest_whose_journals_are_not_a_list_of_paths_is_refused(tmp_path):
    """`journals` is a list of relative paths or absent; anything else is not the shape the Contract names."""
    for wrong in ("ingest-sample.db", [3], [None]):
        backup, _ = a_backup(tmp_path, journals=wrong)
        (backup / MANIFEST_NAME).write_text(
            json.dumps(
                {
                    "format": 1,
                    "made": "2026-12-27T13:48:00.123456+00:00",
                    "versions": dict(VERSIONS),
                    "episodes": 3,
                    "graph": "graph.rl",
                    "journal": None,
                    "journals": wrong,
                    "files": [
                        {
                            "path": "graph.rl",
                            "bytes": len(FILE_BYTES),
                            "sha256": hashlib.sha256(FILE_BYTES).hexdigest(),
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )

        assert refused(backup).code == "RESTORE_MANIFEST"
