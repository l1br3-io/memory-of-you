"""The WAV container: the one form the route answers, wrapped from the worker's frames with the standard library's `wave`, and nothing else."""

import io
import wave

# The rate a voice names, bounded as the contract says; a rate outside is
# not a voice this server was given.
MIN_RATE = 8000
MAX_RATE = 48000


def wrap_pcm16(pcm: bytes, sample_rate: int) -> bytes:
    """A WAV of the contract around `pcm`: one channel, 16 bits a frame, `sample_rate` a second, the 44 bytes the library writes and then the frames as they are.

    A rule the frames break is refused here and named by the rule, never by
    a byte: the frames are the answer's words, and no message of a refusal
    holds one.
    """
    if not pcm:
        raise ValueError("the frames were empty")
    if not MIN_RATE <= sample_rate <= MAX_RATE:
        raise ValueError(f"the rate was outside {MIN_RATE} to {MAX_RATE}")
    if len(pcm) % 2:
        raise ValueError("the frames were an odd number of bytes")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(sample_rate)
        writer.writeframes(pcm)
    return buffer.getvalue()
