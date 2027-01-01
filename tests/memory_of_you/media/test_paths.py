"""Every refusal of Behaviour 9, one test each, each raised before any open, and the path that passes (SPEC-telegram-media.md, Task 4)."""

import os

import pytest

from memory_of_you.media import Left
from memory_of_you.media.paths import medium_path

SENTENCE = "(File not included. Change data exporting settings to download.)"


@pytest.fixture
def watch_opens(monkeypatch):
    """Record every `os.open` the test would make: a refusal happens before any."""
    opened = []
    real = os.open

    def watched(path, *args, **kwargs):
        opened.append(os.fspath(path))
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, "open", watched)
    return opened


def _folder(tmp_path):
    folder = tmp_path / "export"
    (folder / "files").mkdir(parents=True)
    (folder / "files" / "notes.txt").write_bytes(b"content")
    return folder


def test_the_passing_path_is_the_path_under_the_folder(tmp_path, watch_opens):
    folder = _folder(tmp_path)

    assert medium_path(folder, "files/notes.txt") == folder / "files" / "notes.txt"
    assert watch_opens == []


def test_an_exporter_sentence_is_not_included(tmp_path, watch_opens):
    folder = _folder(tmp_path)

    with pytest.raises(Left) as raised:
        medium_path(folder, SENTENCE)

    assert raised.value.reason == "not included"
    assert watch_opens == []


def test_an_absolute_path_is_not_there(tmp_path, watch_opens):
    folder = _folder(tmp_path)

    with pytest.raises(Left) as raised:
        medium_path(folder, str(folder / "files" / "notes.txt"))

    assert raised.value.reason == "not there"
    assert watch_opens == []


@pytest.mark.parametrize("path", ["files//notes.txt", "files/notes.txt/", ""])
def test_an_empty_part_is_not_there(tmp_path, path, watch_opens):
    folder = _folder(tmp_path)

    with pytest.raises(Left) as raised:
        medium_path(folder, path)

    assert raised.value.reason == "not there"
    assert watch_opens == []


def test_a_dot_part_is_not_there(tmp_path, watch_opens):
    folder = _folder(tmp_path)

    with pytest.raises(Left) as raised:
        medium_path(folder, "files/./notes.txt")

    assert raised.value.reason == "not there"
    assert watch_opens == []


def test_a_dotdot_part_inside_the_folder_is_not_there(tmp_path, watch_opens):
    folder = _folder(tmp_path)

    with pytest.raises(Left) as raised:
        medium_path(folder, "files/../files/notes.txt")

    assert raised.value.reason == "not there"
    assert watch_opens == []


def test_a_nul_in_a_path_is_not_there(tmp_path, watch_opens):
    folder = _folder(tmp_path)

    with pytest.raises(Left) as raised:
        medium_path(folder, "files/notes.txt\x00")

    assert raised.value.reason == "not there"
    assert watch_opens == []


def test_a_missing_file_is_not_there(tmp_path, watch_opens):
    folder = _folder(tmp_path)

    with pytest.raises(Left) as raised:
        medium_path(folder, "files/absent.txt")

    assert raised.value.reason == "not there"
    assert watch_opens == []


def test_a_link_inside_the_folder_is_not_a_regular_file(tmp_path, watch_opens):
    folder = _folder(tmp_path)
    (folder / "files" / "linked.txt").symlink_to(folder / "files" / "notes.txt")

    with pytest.raises(Left) as raised:
        medium_path(folder, "files/linked.txt")

    assert raised.value.reason == "not there"
    assert watch_opens == []


def test_a_link_out_of_the_folder_is_not_there_and_its_target_is_never_opened(
    tmp_path, watch_opens
):
    folder = _folder(tmp_path)
    sentinel = tmp_path / "sentinel.txt"
    sentinel.write_bytes(b"MARKER-outside")
    (folder / "files" / "out.txt").symlink_to(sentinel)

    with pytest.raises(Left) as raised:
        medium_path(folder, "files/out.txt")

    assert raised.value.reason == "not there"
    assert watch_opens == []
    assert sentinel.read_bytes() == b"MARKER-outside"


def test_a_traversal_out_of_the_folder_is_not_there_and_its_target_is_never_opened(
    tmp_path, watch_opens
):
    folder = _folder(tmp_path)
    sentinel = tmp_path / ".ssh" / "id_rsa"
    sentinel.parent.mkdir()
    sentinel.write_bytes(b"MARKER-outside")

    with pytest.raises(Left) as raised:
        medium_path(folder, "../../../.ssh/id_rsa")

    assert raised.value.reason == "not there"
    assert watch_opens == []
    assert sentinel.read_bytes() == b"MARKER-outside"


def test_a_regular_file_below_a_linked_folder_is_not_there(tmp_path, watch_opens):
    folder = _folder(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_bytes(b"MARKER-outside")
    (folder / "linked-folder").symlink_to(outside, target_is_directory=True)

    with pytest.raises(Left) as raised:
        medium_path(folder, "linked-folder/secret.txt")

    assert raised.value.reason == "not there"
    assert watch_opens == []
    assert (outside / "secret.txt").read_bytes() == b"MARKER-outside"


def test_a_fifo_named_as_a_photo_is_not_there_and_does_not_hang(tmp_path, watch_opens):
    folder = _folder(tmp_path)
    os.mkfifo(folder / "files" / "photo.jpg")

    with pytest.raises(Left) as raised:
        medium_path(folder, "files/photo.jpg")

    assert raised.value.reason == "not there"
    assert watch_opens == []
