"""The worker: the child that holds the engine, so what the engine writes and what ends it ends here and not the server.

The one module of the server that imports `sherpa_onnx`, and it does so
inside `main`: a server that never starts a worker never loads it. Nothing
here imports what `pyproject.toml` does not declare, and the frames are
packed by the standard library's `struct`. Nothing is written to the
standard streams: where they go is the server's business.
"""

import base64
import json
import socket
import struct
import sys
from typing import Any, BinaryIO

from memory_of_you.tts.protocol import ProtocolError, read_line

# What one sample becomes, as the engine's own wave writer writes it: times
# 32767, cut to a whole number towards zero, held at both ends.
SCALE = 32767
LOW, HIGH = -32768, 32767


def frames_of(samples: list[float]) -> bytes:
    """The samples as the engine's own writer would write them: little-endian int16, one frame a sample."""
    frames = []
    for sample in samples:
        whole = int(sample * SCALE)  # int() cuts towards zero, as the writer does
        frames.append(min(max(whole, LOW), HIGH))
    return struct.pack(f"<{len(frames)}h", *frames)


def send(connection: socket.socket, reply: dict[str, Any]) -> None:
    """One reply, one line, over the socket the parent holds the other end of."""
    connection.sendall((json.dumps(reply) + "\n").encode("utf-8"))


def load(configure: dict[str, Any]) -> tuple[Any, int]:
    """The engine built from the line the parent sent, with the speaker to ask for beside it: the voice, its tokens and its lexicon, the rule beside them."""
    import sherpa_onnx

    vits = sherpa_onnx.OfflineTtsVitsModelConfig(
        model=configure["model"],
        lexicon=configure["lexicon"],
        tokens=configure["tokens"],
    )
    model = sherpa_onnx.OfflineTtsModelConfig(
        vits=vits,
        num_threads=configure["threads"],
        debug=False,
        provider="cpu",
    )
    config = sherpa_onnx.OfflineTtsConfig(
        model=model,
        rule_fsts=configure["rule_fsts"],
    )
    return sherpa_onnx.OfflineTts(config), configure["speaker"]


def main(socket: int) -> int:
    """The child's entry: the configuration read first, the engine loaded once, and one reply a request until the socket's end.

    A failure before the engine is ready is one answer and status 1; a line
    that is not a request is status 2; the parent's end is status 0.
    """
    from socket import socket as make_socket

    connection = make_socket(fileno=socket)
    try:
        return _serve(connection)
    finally:
        # The descriptor is not the worker's to close: the end of its
        # process closes it, and the parent holds the other judgment.
        connection.detach()


def _serve(connection: socket.socket) -> int:
    """The worker's whole run over one connection: ready, then one reply a request."""
    # Unbuffered, so a read returns what is there: a buffered read would
    # hold a short line until its chunk was full.
    file: BinaryIO = connection.makefile("rb", buffering=0)
    try:
        settings = read_line(file)
        engine, speaker = load(settings)
    except Exception as error:  # noqa: BLE001 - the engine's own failure, named by its class
        send(
            connection,
            {"ready": False, "error": f"{type(error).__name__}: {error}"},
        )
        return 1
    send(
        connection,
        {
            "ready": True,
            "sample_rate": engine.sample_rate,
            "speakers": engine.num_speakers,
            "lang": engine.lang,
        },
    )
    while True:
        try:
            request = read_line(file)
        except EOFError:
            return 0
        except ProtocolError:
            return 2
        if "id" not in request or "text" not in request:
            return 2
        id_ = request["id"]
        try:
            audio = engine.generate(request["text"], sid=speaker)
        except Exception as error:  # noqa: BLE001 - the engine's own failure, named by its class
            send(connection, {"id": id_, "error": type(error).__name__})
            continue
        samples = audio.samples
        if not samples:
            send(connection, {"id": id_, "error": "EMPTY"})
            continue
        send(
            connection,
            {
                "id": id_,
                "sample_rate": audio.sample_rate,
                "pcm16": base64.b64encode(frames_of(samples)).decode("ascii"),
            },
        )


if __name__ == "__main__":
    raise SystemExit(main(int(sys.argv[1])))
