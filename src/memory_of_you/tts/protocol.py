"""The worker's protocol: one JSON object a line, UTF-8, over the socket, written and read and checked in one place.

The lines are the only thing the server and its worker say to each other.
A reply is checked here before anything is made of it: the rate it names
and the frames it carries are the worker's word, and the worker is a child
that may be wrong.
"""

import base64
import json
from typing import Any, BinaryIO

from memory_of_you.tts.settings import TtsSettings
from memory_of_you.tts.wav import MAX_RATE, MIN_RATE

# A reply is one line of at most this many bytes: a worker that keeps
# sending without a new line is cut off here, and not by memory.
LINE_LIMIT = 64 * 1024 * 1024

# Read in pieces, so a line without its end is caught at the cap and never
# held whole.
_CHUNK = 64 * 1024


class ProtocolError(Exception):
    """A line that is not one JSON object of the expected shape."""


def configure_line(settings: TtsSettings) -> bytes:
    """The worker's settings, one line: the four files as strings, the rule empty when it is not set, the speaker and the threads, ASCII only whatever the paths hold."""
    configuration = {
        "model": "" if settings.tts_model is None else str(settings.tts_model),
        "tokens": "" if settings.tts_tokens is None else str(settings.tts_tokens),
        "lexicon": "" if settings.tts_lexicon is None else str(settings.tts_lexicon),
        "rule_fsts": (
            "" if settings.tts_rule_fsts is None else str(settings.tts_rule_fsts)
        ),
        "speaker": settings.tts_speaker,
        "threads": settings.tts_threads,
    }
    return (json.dumps(configuration) + "\n").encode("ascii")


def request_line(id: int, text: str) -> bytes:
    """One request, one line: the text as it is, escaped by JSON, so no text of an answer can make a second line or end the first."""
    return (json.dumps({"id": id, "text": text}) + "\n").encode("utf-8")


def read_line(stream: BinaryIO) -> dict[str, Any]:
    """One line and the object it holds; the stream's end before a line is `EOFError`, and anything that is not one JSON object is `ProtocolError`.

    The stream is read in pieces, so it is to be unbuffered or raw: a
    buffered read would hold a short line until its chunk was full, and a
    line past the cap would be held whole in memory before the check.
    """
    buffer = bytearray()
    while True:
        chunk = stream.read(_CHUNK)
        if chunk == b"":
            if not buffer:
                raise EOFError("the stream ended before a line")
            raise ProtocolError("the line had no new line")
        end = chunk.find(b"\n")
        if end != -1:
            buffer += chunk[: end + 1]
            break
        buffer += chunk
        if len(buffer) > LINE_LIMIT:
            raise ProtocolError("the line went past the cap")
    try:
        parsed = json.loads(bytes(buffer))
    except ValueError:
        raise ProtocolError("the line was not JSON") from None
    if not isinstance(parsed, dict):
        raise ProtocolError("the line was not an object")
    return parsed


def pcm_of(reply: dict[str, Any], id: int) -> tuple[bytes, int]:
    """The reply's frames and the rate they run at, once the reply is checked; `ProtocolError` for a reply off the protocol, naming the rule and nothing of what broke it."""
    if reply.get("id") != id:
        raise ProtocolError("the reply answered another request")
    rate = reply.get("sample_rate")
    if isinstance(rate, bool) or not isinstance(rate, int):
        raise ProtocolError("the reply named no whole rate")
    if not MIN_RATE <= rate <= MAX_RATE:
        raise ProtocolError(f"the rate was outside {MIN_RATE} to {MAX_RATE}")
    pcm16 = reply.get("pcm16")
    if not isinstance(pcm16, str):
        raise ProtocolError("the reply carried no frames")
    try:
        pcm = base64.b64decode(pcm16, validate=True)
    except ValueError:
        raise ProtocolError("the frames were not base64") from None
    if not pcm:
        raise ProtocolError("the frames were empty")
    if len(pcm) % 2:
        raise ProtocolError("the frames were an odd number of bytes")
    return pcm, rate
