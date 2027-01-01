"""The WAV container into samples: the one place the body of a request is read as audio.

The contract the page writes is narrower than what `wave` opens: format 1
alone, one channel, 16000 a second, 16 bits a frame, a whole number of
frames, at least one, and all of the data chunk in the body. The chunks are
walked first for what `wave` does not check; `wave` then reads the frames,
and what it raises is refused too. Nothing of a refusal carries text: the
api answers its own fixed message, and no sample or byte of the audio is
ever logged.
"""

import struct
import sys
import wave
from array import array
from io import BytesIO

SAMPLE_RATE = 16_000


class BadWav(Exception):
    """The body is not a WAV of the contract.

    Raised bare, with no text: nothing of a refusal is logged, and the api
    answers its fixed message.
    """


def read_wav(data: bytes) -> array:
    """The samples of a WAV of the contract: one float a frame, each divided by 32768.

    The samples are little-endian in the file and the engine takes any
    sequence of floats, so the frames go through `array("h")` and out as
    normalized floats; on a host whose order is the other one the array is
    byte-swapped first, of which this project has none.
    """
    walk(data)
    try:
        with wave.open(BytesIO(data), "rb") as reader:
            frames = reader.readframes(reader.getnframes())
    except (wave.Error, EOFError):
        raise BadWav from None
    samples = array("h")
    samples.frombytes(frames)
    if sys.byteorder == "big":
        samples.byteswap()
    return array("f", (sample / 32768 for sample in samples))


def walk(data: bytes) -> None:
    """Raise `BadWav` unless the chunks say the container is the contract's.

    The first `fmt ` chunk is checked and the first `data` chunk ends the
    walk: what follows it is not read, as `wave` reads none of it either.
    """
    if len(data) < 12 or data[0:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise BadWav
    cursor = 12
    format_read = False
    while cursor < len(data):
        if len(data) - cursor < 8:
            raise BadWav  # a chunk header that is not all there
        name = data[cursor : cursor + 4]
        size = int.from_bytes(data[cursor + 4 : cursor + 8], "little")
        body_at = cursor + 8
        if body_at + size > len(data):
            raise BadWav  # a size that names bytes the body does not hold
        if name == b"fmt ":
            check_format(data[body_at : body_at + size])
            format_read = True
        elif name == b"data":
            if not format_read or size == 0 or size % 2 != 0:
                raise BadWav
            return
        cursor = body_at + size
    raise BadWav  # the walk ended without a data chunk


def check_format(body: bytes) -> None:
    """Raise `BadWav` unless the `fmt ` chunk says what the contract takes.

    An extended header is refused as well, PCM or not: the page writes
    format 1 alone, and a sub-format it did not write is not read.
    """
    if len(body) < 16:
        raise BadWav
    audio_format, channels, rate, _byte_rate, _block_align, bits = struct.unpack_from(
        "<HHLLHH", body
    )
    if (audio_format, channels, rate, bits) != (1, 1, SAMPLE_RATE, 16):
        raise BadWav
