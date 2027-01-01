"""The WAV bytes every Python test of this module stands on, built by hand.

Planning decision 23: one builder, the header's every field an argument, a
`data` size of the test's choosing, and chunks before or after `data`. No
test reads a fixture file: the bytes it stands on are built where it stands
on them, so every way to break the container is one argument away.
"""

import struct

# A chunk as the tests name it: its id and its body.
type Chunk = tuple[bytes, bytes]

# The sub-format GUID an extended `fmt ` chunk names, little-endian: 1 for
# PCM, 3 for IEEE float (00000001- and 00000003-0000-0010-8000-00aa00389b71,
# the two wave.py itself derives).
SUBFORMAT_PCM = b"\x01\x00\x00\x00\x00\x00\x10\x00\x80\x00\x00\xaa\x008\x9b\x71"
SUBFORMAT_FLOAT = b"\x03\x00\x00\x00\x00\x00\x10\x00\x80\x00\x00\xaa\x008\x9b\x71"

# 0xFFFE, the format tag of an extended header.
EXTENSIBLE = 0xFFFE


def chunk(id_: bytes, body: bytes) -> bytes:
    """A RIFF chunk on the wire: its id, the size of its body, the body."""
    return id_ + struct.pack("<L", len(body)) + body


def fmt_pcm(
    *,
    audio_format: int = 1,
    channels: int = 1,
    sample_rate: int = 16_000,
    byte_rate: int | None = None,
    block_align: int | None = None,
    bits_per_sample: int = 16,
    extended: bytes = b"",
) -> bytes:
    """The body of a `fmt ` chunk: the fields every header carries, in order, with an extended header's own fields after them.

    `byte_rate` and `block_align` follow from the rest when a test does not
    give them: the rate times the bytes of a frame, the channels times the
    bytes of a sample.
    """
    width = (bits_per_sample + 7) // 8
    align = block_align if block_align is not None else channels * width
    rate = byte_rate if byte_rate is not None else sample_rate * align
    fields = struct.pack(
        "<HHLLHH", audio_format, channels, sample_rate, rate, align, bits_per_sample
    )
    return fields + extended


def fmt_extensible(sub_format: bytes) -> bytes:
    """The body of an extended `fmt ` chunk: the sixteen fields, then the extension's own (a size, the valid bits, a channel mask) and the sub-format."""
    return fmt_pcm(
        audio_format=EXTENSIBLE,
        extended=struct.pack("<HHL", 22, 16, 1) + sub_format,
    )


def wav_bytes(
    *,
    frames: bytes = b"",
    riff_size: int | None = None,
    form: bytes = b"WAVE",
    with_fmt: bool = True,
    fmt_size: int | None = None,
    fmt_body: bytes | None = None,
    audio_format: int = 1,
    channels: int = 1,
    sample_rate: int = 16_000,
    byte_rate: int | None = None,
    block_align: int | None = None,
    bits_per_sample: int = 16,
    with_data: bool = True,
    data_size: int | None = None,
    data_before_fmt: bool = False,
    before: tuple[Chunk, ...] = (),
    after: tuple[Chunk, ...] = (),
) -> bytes:
    """The bytes of a RIFF/WAVE file, every field of its header an argument.

    `frames` are the sample bytes the `data` chunk carries; `data_size` is
    only what its header declares, so a file whose size runs past what it
    holds is one argument away. `fmt_size` is what the `fmt ` header
    declares; zero writes a `fmt ` chunk of no size at all, no body. `before`
    and `after` are whole chunks, the first between `fmt ` and `data`, the
    second past `data`. `riff_size` is the size RIFF itself declares; left
    out it is the file's own, the form and every chunk counted, which the
    plain 44-byte layout reaches as 36 and the declared data size.
    """
    declared_data = struct.pack("<L", len(frames) if data_size is None else data_size)
    data = b"data" + declared_data + frames

    if fmt_size == 0:
        fmt = b"fmt " + struct.pack("<L", 0)
    else:
        body = (
            fmt_body
            if fmt_body is not None
            else fmt_pcm(
                audio_format=audio_format,
                channels=channels,
                sample_rate=sample_rate,
                byte_rate=byte_rate,
                block_align=block_align,
                bits_per_sample=bits_per_sample,
            )
        )
        fmt = (
            b"fmt "
            + struct.pack("<L", len(body) if fmt_size is None else fmt_size)
            + body
        )

    parts: list[bytes] = [form]
    if data_before_fmt:
        parts += ([data] if with_data else []) + ([fmt] if with_fmt else [])
    else:
        parts += ([fmt] if with_fmt else []) + [
            chunk(id_, body) for id_, body in before
        ]
        if with_data:
            parts.append(data)
    parts += [chunk(id_, body) for id_, body in after]
    laid_out = b"".join(parts)
    size = riff_size if riff_size is not None else 4 + len(laid_out)
    return b"RIFF" + struct.pack("<L", size) + laid_out
