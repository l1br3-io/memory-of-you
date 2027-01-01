"""Premise 6: what the standard library's `wave` writes, pinned as the library does it; and the container the route answers, built on it.

The module's own writer is built on this: the header it is to answer with is
the 44 bytes `wave` writes, and no case of the library is guessed at. A case
that goes otherwise rewrites the contract's WAV paragraph, and the owner is
told; that is the one premise without a stop rule.
"""

import io
import struct
import wave

import pytest

from memory_of_you.tts.wav import wrap_pcm16


def written(*, frames: bytes, sample_rate: int) -> bytes:
    """A single-channel, 16-bit WAV written by the library itself, as bytes."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(sample_rate)
        writer.writeframes(frames)
    return buffer.getvalue()


def header_fields(data: bytes) -> list:
    """The header's every field, in order, the numbers unpacked little-endian."""
    return [
        data[0:4],
        struct.unpack_from("<L", data, 4)[0],
        data[8:12],
        data[12:16],
        struct.unpack_from("<L", data, 16)[0],
        struct.unpack_from("<H", data, 20)[0],
        struct.unpack_from("<H", data, 22)[0],
        struct.unpack_from("<L", data, 24)[0],
        struct.unpack_from("<L", data, 28)[0],
        struct.unpack_from("<H", data, 32)[0],
        struct.unpack_from("<H", data, 34)[0],
        data[36:40],
        struct.unpack_from("<L", data, 40)[0],
    ]


def test_two_frames_are_written_as_the_44_bytes_of_the_contract_at_16000():
    frames = struct.pack("<2h", 1, -2)
    data = written(frames=frames, sample_rate=16000)

    # The header is the contract's 44 bytes; the two frames follow it.
    assert len(data) == 48
    assert header_fields(data) == [
        b"RIFF",
        40,
        b"WAVE",
        b"fmt ",
        16,
        1,
        1,
        16000,
        32000,
        2,
        16,
        b"data",
        4,
    ]
    assert data[44:] == frames


def test_the_same_header_at_22050_carries_the_models_rate():
    frames = struct.pack("<2h", 3, -4)
    data = written(frames=frames, sample_rate=22050)

    assert len(data) == 48
    assert header_fields(data) == [
        b"RIFF",
        40,
        b"WAVE",
        b"fmt ",
        16,
        1,
        1,
        22050,
        44100,
        2,
        16,
        b"data",
        4,
    ]
    assert data[44:] == frames


def test_five_bytes_are_written_as_five_with_two_frames_declared():
    # The library writes an odd count as it was given and declares two frames,
    # 5 // 2. The module refuses an odd count, so it never answers such a
    # file; the pin is what the library does, not what the module answers.
    data = written(frames=b"\x01\x02\x03\x04\x05", sample_rate=16000)

    assert len(data) == 49
    assert struct.unpack_from("<L", data, 4)[0] == 41
    assert struct.unpack_from("<L", data, 40)[0] == 5
    assert data[44:] == b"\x01\x02\x03\x04\x05"
    with wave.open(io.BytesIO(data), "rb") as reader:
        assert reader.getnframes() == 2


# ---- wrap_pcm16: the container the route answers ----


def test_the_wrapper_answers_what_the_library_itself_writes():
    frames = struct.pack("<4h", 0, 100, -100, 200)

    assert wrap_pcm16(frames, 16000) == written(frames=frames, sample_rate=16000)
    assert wrap_pcm16(frames, 22050) == written(frames=frames, sample_rate=22050)


def test_the_wrapped_file_carries_the_frames_whole():
    frames = struct.pack("<2h", 7, -8)
    data = wrap_pcm16(frames, 22050)

    assert header_fields(data)[:13] == [
        b"RIFF",
        40,
        b"WAVE",
        b"fmt ",
        16,
        1,
        1,
        22050,
        44100,
        2,
        16,
        b"data",
        4,
    ]
    assert data[44:] == frames


@pytest.mark.parametrize("pcm", [b"", b"\x00"], ids=["no frames", "half a frame"])
def test_frames_that_cannot_be_a_whole_frame_are_refused_naming_the_rule(pcm):
    with pytest.raises(ValueError) as refusal:
        wrap_pcm16(pcm, 22050)
    # The rule is named, and no byte of what broke it.
    assert str(refusal.value)
    assert "22050" not in str(refusal.value)


@pytest.mark.parametrize(
    "rate", [7999, 48001, 0, -22050], ids=["too low", "too high", "zero", "negative"]
)
def test_a_rate_outside_the_bounds_is_refused_naming_the_rule(rate):
    frames = struct.pack("<2h", 1, -1)

    with pytest.raises(ValueError):
        wrap_pcm16(frames, rate)
