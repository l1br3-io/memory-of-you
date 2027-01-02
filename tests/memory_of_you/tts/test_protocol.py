"""The protocol's lines: the configuration and the request the server sends, the reply it reads, and the reply's check, all in one place.

Every rule of the wire is pinned here: one JSON object a line, UTF-8, a
line of at most the cap, a reply that names the request it answers and
carries a rate a voice can have and an even, non-zero number of frames.
"""

import base64
import io
import json
import struct

import pytest

from memory_of_you.tts.protocol import (
    LINE_LIMIT,
    ProtocolError,
    configure_line,
    pcm_of,
    read_line,
    request_line,
)
from memory_of_you.tts.settings import TtsSettings


def a_stream(*lines: bytes) -> io.BytesIO:
    return io.BytesIO(b"".join(lines))


# ---- The cap ----


def test_the_line_cap_is_64_mib():
    assert LINE_LIMIT == 64 * 1024 * 1024


# ---- configure_line: the worker's settings ----


def test_the_configuration_is_one_line_of_one_object_with_the_settings(monkeypatch):
    monkeypatch.setenv("MOY_TTS_MODEL", "/voices/lessac.onnx")
    monkeypatch.setenv("MOY_TTS_TOKENS", "/voices/tokens.txt")
    monkeypatch.setenv("MOY_TTS_LEXICON", "/voices/lexicon.txt")
    monkeypatch.setenv("MOY_TTS_RULE_FSTS", "/voices/english_tn.fst")

    line = configure_line(TtsSettings(tts_speaker=2, tts_threads=1))

    assert line.endswith(b"\n")
    assert line.count(b"\n") == 1
    configuration = json.loads(line)
    assert configuration == {
        "model": "/voices/lessac.onnx",
        "tokens": "/voices/tokens.txt",
        "lexicon": "/voices/lexicon.txt",
        "rule_fsts": "/voices/english_tn.fst",
        "speaker": 2,
        "threads": 1,
    }


def test_a_setting_left_out_is_the_empty_string_in_the_configuration():
    line = configure_line(TtsSettings())

    configuration = json.loads(line)
    assert configuration["model"] == ""
    assert configuration["tokens"] == ""
    assert configuration["lexicon"] == ""
    assert configuration["rule_fsts"] == ""


def test_the_configuration_is_ascii_only_even_with_characters_outside_it(monkeypatch):
    monkeypatch.setenv("MOY_TTS_MODEL", "/voïces/lessák.onnx")
    monkeypatch.setenv("MOY_TTS_TOKENS", '/vo"ices/tok"ens.txt')

    line = configure_line(TtsSettings())

    line.decode("ascii")  # raises outside ASCII
    assert line.count(b"\n") == 1
    configuration = json.loads(line)
    assert configuration["model"] == "/voïces/lessák.onnx"
    assert configuration["tokens"] == '/vo"ices/tok"ens.txt'


# ---- request_line: one request ----


def test_a_request_is_one_line_of_the_id_and_the_text():
    line = request_line(3, "one question")

    assert line.endswith(b"\n")
    assert line.count(b"\n") == 1
    assert json.loads(line) == {"id": 3, "text": "one question"}


def test_a_text_with_a_new_line_a_quote_and_a_character_outside_the_basic_plane_makes_one_line():
    text = 'first\nsecond "quoted" 😴'

    line = request_line(7, text)

    assert line.count(b"\n") == 1
    assert json.loads(line) == {"id": 7, "text": text}


# ---- read_line: one reply ----


def test_an_empty_stream_ends_the_line_before_it_begins():
    with pytest.raises(EOFError):
        read_line(a_stream())


def test_bytes_with_no_new_line_are_not_a_line():
    with pytest.raises(ProtocolError):
        read_line(a_stream(b'{"ready": true}'))


def test_a_line_past_the_cap_is_refused(monkeypatch):
    # The cap is read at the call, so the test turns it down and no test
    # holds 64 MiB to prove the rule.
    monkeypatch.setattr("memory_of_you.tts.protocol.LINE_LIMIT", 64)
    with pytest.raises(ProtocolError):
        read_line(a_stream(b"a" * 65 + b"\n"))


def test_a_line_of_the_cap_is_read_whole(monkeypatch):
    monkeypatch.setattr("memory_of_you.tts.protocol.LINE_LIMIT", 64)
    object_ = {"ready": True}
    line = json.dumps(object_).encode() + b"\n"
    assert len(line) <= 64
    assert read_line(a_stream(line)) == object_


def test_text_that_is_not_json_is_refused():
    with pytest.raises(ProtocolError):
        read_line(a_stream(b"this is not json\n"))


def test_json_that_is_not_an_object_is_refused():
    with pytest.raises(ProtocolError):
        read_line(a_stream(b"[1, 2]\n"))
    with pytest.raises(ProtocolError):
        read_line(a_stream(b'"a string"\n'))
    with pytest.raises(ProtocolError):
        read_line(a_stream(b"7\n"))


# ---- pcm_of: the reply's check ----


def a_reply(pcm: bytes, *, id_: int = 1, sample_rate: int = 22050) -> dict:
    return {
        "id": id_,
        "sample_rate": sample_rate,
        "pcm16": base64.b64encode(pcm).decode("ascii"),
    }


def test_the_reply_gives_its_bytes_and_the_rate_they_run_at():
    pcm = struct.pack("<4h", 0, 100, -100, 200)

    assert pcm_of(a_reply(pcm), 1) == (pcm, 22050)


def test_the_id_of_another_request_is_refused():
    pcm = struct.pack("<2h", 1, -1)

    with pytest.raises(ProtocolError):
        pcm_of(a_reply(pcm, id_=2), 1)


def test_a_rate_that_is_missing_or_no_integer_or_out_of_range_is_refused():
    pcm = struct.pack("<2h", 1, -1)
    good = a_reply(pcm)

    without = dict(good)
    del without["sample_rate"]
    with pytest.raises(ProtocolError):
        pcm_of(without, 1)

    true_is_no_integer = good | {"sample_rate": True}
    with pytest.raises(ProtocolError):
        pcm_of(true_is_no_integer, 1)

    with pytest.raises(ProtocolError):
        pcm_of(good | {"sample_rate": 7999}, 1)
    with pytest.raises(ProtocolError):
        pcm_of(good | {"sample_rate": 48001}, 1)


def test_frames_that_are_missing_or_not_base64_or_empty_or_odd_are_refused():
    good = a_reply(b"\x00\x00")

    without = dict(good)
    del without["pcm16"]
    with pytest.raises(ProtocolError):
        pcm_of(without, 1)

    with pytest.raises(ProtocolError):
        pcm_of(good | {"pcm16": "not base64!"}, 1)
    with pytest.raises(ProtocolError):
        pcm_of(good | {"pcm16": ""}, 1)
    with pytest.raises(ProtocolError):
        # One byte is half a frame.
        pcm_of(good | {"pcm16": base64.b64encode(b"\x00").decode("ascii")}, 1)


def test_a_rule_that_breaks_is_named_and_no_byte_is():
    # The rules name the rule, never a byte of what broke it.
    try:
        pcm_of({"id": 9, "sample_rate": 22050, "pcm16": "####"}, 1)
    except ProtocolError as error:
        assert "#" not in str(error)
