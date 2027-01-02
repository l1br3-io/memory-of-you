"""The worker the tests start in place of the real one: it speaks the protocol and does what a line of its own arguments tells it.

Started by hand as ``python fake_worker.py [--mode M] [--journal P]
[--start-delay S] [--hang-at W] [--stray F] [--ignore-term] <fd>``, the
socket's descriptor last, as the real worker's is. It reads the
configuration line from the socket first, answers over the same socket, and
prints nothing: its three standard streams are the caller's business, and
the journal, when a path is given, is its one record.
"""

import argparse
import base64
import json
import os
import signal
import socket
import stat
import struct
import sys
import time

# The frames `answer` replies with, as the ready line names them: four
# little-endian int16 samples.
FRAMES = struct.pack("<4h", 0, 100, -100, 200)


class Journal:
    """The worker's one record, a line an event, in the order they happened; None writes nothing."""

    def __init__(self, path: str | None) -> None:
        self._path = path

    def write(self, line: str) -> None:
        if self._path is None:
            return
        with open(self._path, "a", encoding="utf-8") as file:
            file.write(line + "\n")


def is_socket(fd: int) -> bool:
    """Whether the descriptor names a socket, as the mode `inherit` reports it."""
    try:
        return stat.S_ISSOCK(os.fstat(fd).st_mode)
    except OSError:
        return False


def is_open(fd: int) -> bool:
    """Whether the descriptor is open in this process, as the mode `inherit` reports it."""
    try:
        os.fstat(fd)
    except OSError:
        return False
    return True


def send_line(connection: socket.socket, line: bytes) -> None:
    connection.sendall(line + b"\n")


def ready_line(mode: str, fd: int, stray: int | None) -> bytes:
    """The worker's first answer: the engine's facts, or, for `inherit`, what the child was given."""
    if mode == "inherit":
        return json.dumps(
            {
                "ready": True,
                "socket": is_socket(fd),
                "stray": stray is not None and is_open(stray),
            }
        ).encode("utf-8")
    return json.dumps(
        {"ready": True, "sample_rate": 22050, "speakers": 1, "lang": "en-us"}
    ).encode("utf-8")


def reply_line(mode: str, id_: int) -> bytes:
    """The answer to one request, of the mode the arguments told."""
    if mode == "garbage":
        return b"this is not json"
    if mode == "wrong-id":
        return json.dumps(
            {
                "id": id_ + 1,
                "sample_rate": 22050,
                "pcm16": base64.b64encode(FRAMES).decode("ascii"),
            }
        ).encode("utf-8")
    if mode == "empty":
        return json.dumps({"id": id_, "sample_rate": 22050, "pcm16": ""}).encode(
            "utf-8"
        )
    if mode == "error":
        return json.dumps({"id": id_, "error": "EMPTY"}).encode("utf-8")
    if mode == "inherit":
        return ready_line(mode, -1, None)
    return json.dumps(
        {
            "id": id_,
            "sample_rate": 22050,
            "pcm16": base64.b64encode(FRAMES).decode("ascii"),
        }
    ).encode("utf-8")


def ends_at_the_first_request(mode: str) -> bool:
    return mode == "die"


def parse_arguments(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--mode", default="answer")
    parser.add_argument("--journal", default=None)
    parser.add_argument("--start-delay", type=float, default=None)
    parser.add_argument("--hang-at", choices=["start", "request"], default=None)
    parser.add_argument("--stray", type=int, default=None)
    parser.add_argument("--ignore-term", action="store_true")
    # The socket's descriptor, last, as the real worker's is.
    parser.add_argument("fd", type=int)
    return parser.parse_args(argv)


def main() -> int:
    arguments = parse_arguments(sys.argv[1:])
    journal = Journal(arguments.journal)
    journal.write("start")

    if arguments.ignore_term:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    else:

        def taken(signum, frame):
            journal.write("term")
            os._exit(0)

        signal.signal(signal.SIGTERM, taken)

    if arguments.mode == "exit":
        # Before answering anything, with the process's own hand.
        os._exit(7)

    connection = socket.socket(fileno=arguments.fd)
    file = connection.makefile("rb")
    line = file.readline()
    if line == b"":
        journal.write("eof")
        return 0
    journal.write("config")

    hangs_at_the_start = arguments.mode == "hang" and arguments.hang_at != "request"
    if hangs_at_the_start:
        # Never answers the configuration: silence past any timeout.
        while True:
            time.sleep(3600)

    if arguments.start_delay is not None:
        time.sleep(arguments.start_delay)
    send_line(connection, ready_line(arguments.mode, arguments.fd, arguments.stray))
    journal.write("ready")

    while True:
        line = file.readline()
        if line == b"":
            journal.write("eof")
            return 0
        request = json.loads(line)
        id_ = request["id"]
        journal.write(f"request {id_}")
        if arguments.mode == "hang":
            # Answered ready, and never answers a request.
            while True:
                time.sleep(3600)
        if ends_at_the_first_request(arguments.mode):
            os._exit(3)
        send_line(connection, reply_line(arguments.mode, id_))
        journal.write(f"reply {id_}")


if __name__ == "__main__":
    raise SystemExit(main())
