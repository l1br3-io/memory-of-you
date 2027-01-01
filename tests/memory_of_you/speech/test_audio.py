"""Premise 2: the standard library's `wave`, pinned on bytes built by hand.

Every rule of the contract the module reads, and every way to break one, is
here as the installed library behaves (Python 3.12.3, /usr/lib/python3.12/wave.py,
read before these were written). A case that goes otherwise rewrites the
rule of Behaviour 5 to what the library does: this pin has no stop rule, and
the owner is told.
"""

import io
import struct
import wave

from tests.memory_of_you.speech.fixtures import (
    SUBFORMAT_FLOAT,
    SUBFORMAT_PCM,
    chunk,
    fmt_extensible,
    wav_bytes,
)

# Two frames of 16-bit samples, little-endian, in a mono file.
TWO_FRAMES = struct.pack("<hh", 1234, -5678)
FIVE_ODD_BYTES = b"\x01\x00\x01\x00\x00"  # two frames and one byte too many


def read(data: bytes) -> wave.Wave_read:
    """The file opened for reading, as the module will open one."""
    return wave.open(io.BytesIO(data), "rb")


# ---- What wave reads of a WAV of the contract ----


def test_a_wav_of_the_contract_opens_and_reports_its_own_shape():
    with read(wav_bytes(frames=TWO_FRAMES)) as reader:
        assert reader.getnchannels() == 1
        assert reader.getsampwidth() == 2
        assert reader.getframerate() == 16_000
        assert reader.getnframes() == 2


def test_readframes_gives_the_frames_the_data_chunk_carries():
    with read(wav_bytes(frames=TWO_FRAMES)) as reader:
        assert reader.readframes(2) == TWO_FRAMES
        assert reader.readframes(1) == b""  # there is no third frame


# ---- What wave writes: the 44 bytes the page's encoder has to match ----


def test_wave_writes_the_44_bytes_of_two_frames():
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(16_000)
        writer.setnframes(2)
        writer.writeframes(TWO_FRAMES)
    expected = (
        b"RIFF"
        + struct.pack("<L", 40)
        + b"WAVE"
        + b"fmt "
        + struct.pack("<L", 16)
        + struct.pack("<HHLLHH", 1, 1, 16_000, 32_000, 2, 16)
        + b"data"
        + struct.pack("<L", 4)
        + TWO_FRAMES
    )
    assert buffer.getvalue() == expected


# ---- What wave refuses ----


def test_empty_bytes_raise_eoferror():
    try:
        read(b"")
    except EOFError:
        pass
    else:
        raise AssertionError("empty bytes opened")


def test_the_four_bytes_riff_alone_raise_eoferror():
    try:
        read(b"RIFF")
    except EOFError:
        pass
    else:
        raise AssertionError("a bare RIFF id opened")


def test_text_raises_wave_error():
    try:
        read(b"not a wave file at all, just words")
    except wave.Error:
        pass
    else:
        raise AssertionError("text opened")


def test_a_png_raises_wave_error():
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
    try:
        read(png)
    except wave.Error:
        pass
    else:
        raise AssertionError("a PNG opened")


def test_a_riff_file_whose_form_is_not_wave_raises_wave_error():
    body = b"RIFF" + struct.pack("<L", 4) + b"AVI " + b"\x00" * 4
    try:
        read(body)
    except wave.Error:
        pass
    else:
        raise AssertionError("a RIFF file of another form opened")


def test_a_format_of_three_raises_wave_error():
    try:
        read(wav_bytes(frames=TWO_FRAMES, audio_format=3))
    except wave.Error:
        pass
    else:
        raise AssertionError("an IEEE float format tag opened")


def test_an_extended_header_whose_sub_format_is_float_raises_wave_error():
    body = wav_bytes(frames=TWO_FRAMES, fmt_body=fmt_extensible(SUBFORMAT_FLOAT))
    try:
        read(body)
    except wave.Error:
        pass
    else:
        raise AssertionError("an extended float header opened")


def test_a_fmt_chunk_of_no_size_raises_eoferror():
    body = wav_bytes(frames=TWO_FRAMES, fmt_size=0)
    try:
        read(body)
    except EOFError:
        pass
    else:
        raise AssertionError("a fmt chunk of no size opened")


def test_a_data_chunk_before_fmt_raises_wave_error():
    body = wav_bytes(frames=TWO_FRAMES, data_before_fmt=True)
    try:
        read(body)
    except wave.Error:
        pass
    else:
        raise AssertionError("a data chunk before fmt opened")


def test_a_file_with_no_data_chunk_raises_wave_error():
    body = wav_bytes(frames=TWO_FRAMES, with_data=False)
    try:
        read(body)
    except wave.Error:
        pass
    else:
        raise AssertionError("a file without a data chunk opened")


# ---- What wave lets through, each pinned as it is ----


def test_stereo_opens_and_reports_two_channels():
    frames = b"\x01\x00\x02\x00\x03\x00\x04\x00"  # two stereo frames
    with read(wav_bytes(frames=frames, channels=2)) as reader:
        assert reader.getnchannels() == 2
        assert reader.getnframes() == 2


def test_eight_bit_samples_open_and_report_a_width_of_one():
    with read(wav_bytes(frames=b"\x01\x02\x03\x04", bits_per_sample=8)) as reader:
        assert reader.getsampwidth() == 1
        assert reader.getnframes() == 4


def test_a_rate_of_44100_opens_and_is_reported():
    with read(wav_bytes(frames=TWO_FRAMES, sample_rate=44_100)) as reader:
        assert reader.getframerate() == 44_100


def test_an_extended_header_whose_sub_format_is_pcm_opens():
    body = wav_bytes(frames=TWO_FRAMES, fmt_body=fmt_extensible(SUBFORMAT_PCM))
    with read(body) as reader:
        assert reader.getnchannels() == 1
        assert reader.getsampwidth() == 2


def test_a_fmt_that_says_12_bits_in_two_byte_samples_reports_a_width_of_two():
    body = wav_bytes(frames=b"\x01\x00\x02\x00", bits_per_sample=12)
    with read(body) as reader:
        assert reader.getsampwidth() == 2
        assert reader.getnframes() == 2


def test_a_data_chunk_of_five_bytes_reports_two_frames_and_reads_four():
    body = wav_bytes(frames=FIVE_ODD_BYTES)
    with read(body) as reader:
        assert reader.getnframes() == 2
        assert reader.readframes(2) == FIVE_ODD_BYTES[:4]  # the odd byte dropped


def test_a_data_size_that_runs_past_the_end_opens_and_reads_what_there_is():
    body = wav_bytes(frames=b"\x01\x00", data_size=8)  # four frames declared, one held
    with read(body) as reader:
        assert reader.getnframes() == 4  # frames that are not there
        assert reader.readframes(4) == b"\x01\x00"  # what there is, raising nothing


def test_a_data_chunk_of_no_size_reports_no_frame():
    with read(wav_bytes(frames=b"", data_size=0)) as reader:
        assert reader.getnframes() == 0


def test_a_chunk_after_data_changes_nothing():
    body = wav_bytes(frames=TWO_FRAMES, after=((b"LIST", b"a note"),))
    with read(body) as reader:
        assert reader.getnframes() == 2
        assert reader.readframes(2) == TWO_FRAMES


# The builder itself, once: a chunk named by the tests is id, size, body.
def test_the_builder_lays_a_named_chunk_out_as_its_id_its_size_its_body():
    assert chunk(b"LIST", b"ab") == b"LIST" + struct.pack("<L", 2) + b"ab"
