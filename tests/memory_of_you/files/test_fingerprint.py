"""The fingerprint of a folder's reading (SPEC-local-files.md, Task 10, decision 10): over ids, kinds, pieces and the digest of their text, then the reader's version and the two settings, so a touched file changes nothing and a second run sends nothing."""

import os
from hashlib import sha256

import pytest

import memory_of_you.files.folder as folder_module
from memory_of_you.files import read_folder
from memory_of_you.files.fingerprint import folder_fingerprint
from memory_of_you.ingest.settings import IngestSettings

SETTINGS = IngestSettings()


def write(path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_the_fingerprint_is_the_files_their_kinds_pieces_and_digests(tmp_path):
    write(tmp_path / "notes" / "ideas.md", "the train")
    write(tmp_path / "one.txt", "one two")

    reading = read_folder(tmp_path, SETTINGS)
    found = folder_fingerprint(tmp_path, reading)

    segments = []
    for document in sorted(reading.export.chats, key=lambda chat: chat.id):
        pieces = reading.export.messages(document.id)
        digest = sha256(
            "\n".join(piece.text for piece in pieces).encode("utf-8")
        ).hexdigest()[:16]
        segments.append(f"{document.id}:{document.kind}:{len(pieces)}:{digest}")
    assert found == ";".join([*segments, *reading.read_with])


def test_a_touched_file_changes_nothing(tmp_path):
    write(tmp_path / "one.txt", "one")
    before = folder_fingerprint(tmp_path, read_folder(tmp_path, SETTINGS))

    os.utime(tmp_path / "one.txt", (0, 0))

    assert folder_fingerprint(tmp_path, read_folder(tmp_path, SETTINGS)) == before


def test_an_edit_a_rename_a_new_file_and_a_removed_one_move_it(tmp_path):
    write(tmp_path / "one.txt", "one")
    before = folder_fingerprint(tmp_path, read_folder(tmp_path, SETTINGS))

    write(tmp_path / "one.txt", "one, edited")
    assert folder_fingerprint(tmp_path, read_folder(tmp_path, SETTINGS)) != before

    (tmp_path / "one.txt").rename(tmp_path / "renamed.txt")
    assert folder_fingerprint(tmp_path, read_folder(tmp_path, SETTINGS)) != before

    write(tmp_path / "new.txt", "new")
    assert folder_fingerprint(tmp_path, read_folder(tmp_path, SETTINGS)) != before

    (tmp_path / "renamed.txt").unlink()
    assert folder_fingerprint(tmp_path, read_folder(tmp_path, SETTINGS)) != before


@pytest.mark.parametrize(
    "overrides",
    [{"files_max_bytes": 1024}, {"files_encoding": "latin-1"}],
    ids=["another-cap", "another-encoding"],
)
def test_a_reading_under_other_settings_is_another_fingerprint(tmp_path, overrides):
    write(tmp_path / "one.txt", "one")
    before = folder_fingerprint(tmp_path, read_folder(tmp_path, SETTINGS))

    after = folder_fingerprint(
        tmp_path, read_folder(tmp_path, IngestSettings(**overrides))
    )

    assert after != before


def test_an_older_reader_s_version_is_another_fingerprint(tmp_path, monkeypatch):
    write(tmp_path / "one.txt", "one")
    before = folder_fingerprint(tmp_path, read_folder(tmp_path, SETTINGS))

    monkeypatch.setattr(folder_module, "READER_VERSION", "0")

    assert folder_fingerprint(tmp_path, read_folder(tmp_path, SETTINGS)) != before


def test_no_path_is_in_the_fingerprint(tmp_path):
    write(tmp_path / "notes" / "ideas.md", "the train")

    found = folder_fingerprint(tmp_path, read_folder(tmp_path, SETTINGS))

    assert "notes" not in found
    assert "ideas" not in found
