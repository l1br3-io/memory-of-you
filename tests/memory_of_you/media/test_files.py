"""The bytes of a medium (SPEC-telegram-media.md, Task 4): the cap read to one byte, the digest, and the first bytes that name a photo."""

import os
from hashlib import sha256

import pytest

from memory_of_you.ingest.settings import IngestSettings
from memory_of_you.media import Left
from memory_of_you.media.files import Medium, image_type, read_medium


@pytest.fixture(autouse=True)
def no_moy_variables(monkeypatch):
    """No MOY_* variable leaks in from the shell."""
    for name in list(os.environ):
        if name.startswith("MOY_"):
            monkeypatch.delenv(name)


@pytest.fixture
def watch_reads(monkeypatch):
    """Record how many bytes every read obtained, so the cap is seen to the byte."""
    obtained = []
    real = os.read

    def watched(fd, amount):
        block = real(fd, amount)
        obtained.append(len(block))
        return block

    monkeypatch.setattr(os, "read", watched)
    return obtained


def _folder(tmp_path, data: bytes, name: str = "files/photo.jpg"):
    folder = tmp_path / "export"
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return folder


def test_a_medium_at_the_cap_reads_whole_with_its_digest(tmp_path, watch_reads):
    settings = IngestSettings(files_max_bytes=100)
    data = b"x" * 100
    folder = _folder(tmp_path, data)

    medium = read_medium(folder, "files/photo.jpg", settings)

    assert isinstance(medium, Medium)
    assert medium.data == data
    assert medium.sha256 == sha256(data).hexdigest()
    assert sum(watch_reads) == 100


def test_a_medium_over_the_cap_is_too_large_and_reads_one_byte_more(
    tmp_path, watch_reads
):
    settings = IngestSettings(files_max_bytes=100)
    folder = _folder(tmp_path, b"y" * 1000)

    with pytest.raises(Left) as raised:
        read_medium(folder, "files/photo.jpg", settings)

    assert raised.value.reason == "too large"
    assert sum(watch_reads) == 101


def test_a_file_that_cannot_be_opened_after_a_passing_look_is_unreadable(tmp_path):
    settings = IngestSettings(files_max_bytes=100)
    folder = _folder(tmp_path, b"data")
    (folder / "files" / "photo.jpg").chmod(0o000)
    try:
        with pytest.raises(Left) as raised:
            read_medium(folder, "files/photo.jpg", settings)
    finally:
        (folder / "files" / "photo.jpg").chmod(0o644)

    assert raised.value.reason == "unreadable"


def test_a_refused_path_never_reaches_the_open(tmp_path):
    settings = IngestSettings(files_max_bytes=100)
    folder = _folder(tmp_path, b"data")

    with pytest.raises(Left) as raised:
        read_medium(folder, "(File not included.)", settings)

    assert raised.value.reason == "not included"


# ---- The first bytes that name a photo ----


@pytest.mark.parametrize(
    ("data", "type_name"),
    [
        (b"\xff\xd8\xff" + b"rest", "jpeg"),
        (b"\x89\x50\x4e\x47" + b"rest", "png"),
        (b"\x47\x49\x46\x38" + b"rest", "gif"),
        (b"RIFF" + b"\x00\x00\x00\x00" + b"WEBP" + b"rest", "webp"),
    ],
)
def test_each_magic_number_names_its_type(data, type_name):
    assert image_type(data) == type_name


@pytest.mark.parametrize(
    "data",
    [
        b"OggS" + b"rest",
        b"plain text",
        b"",
        b"RIFF" + b"\x00\x00\x00\x00" + b"JPEG" + b"rest",
        b"RIFFWEBP" + b"rest",
    ],
)
def test_anything_else_names_no_type(data):
    assert image_type(data) is None
