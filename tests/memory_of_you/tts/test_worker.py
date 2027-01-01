"""Premise 8: the installed engine is the one this module was read against.

No model file is opened and no engine is built: the pin reads the installed
package's version and the signatures of the classes and the one method the
worker would call. `inspect.signature` answers nothing for this binding
(it raises `ValueError` for each), so every signature is read from the
docstring pybind11 wrote, one parameter and its default at a time. A
disagreement stops the build at the checkpoint after Task 1.
"""

import importlib.metadata
import re
from pathlib import Path
from typing import ClassVar

import pytest

try:
    import sherpa_onnx
    from sherpa_onnx import (
        OfflineTts,
        OfflineTtsConfig,
        OfflineTtsModelConfig,
        OfflineTtsVitsModelConfig,
    )
except ImportError:  # the engine's package is missing: the module is not built
    sherpa_onnx = None
    OfflineTts = None
    OfflineTtsConfig = None
    OfflineTtsModelConfig = None
    OfflineTtsVitsModelConfig = None

# The premise tests read the installed package; the tests of `main` put a
# fake in `sys.modules` and need none of it.
NEEDS_ENGINE = pytest.mark.skipif(
    sherpa_onnx is None, reason="sherpa_onnx is not importable"
)

VERSION = "2.0.4"

REQUIRED = object()  # a parameter the docstring gives no default


def overloads_of(obj) -> list[str]:
    """The parenthesized signatures of the object's docstring, one a line of the overloads pybind11 wrote."""
    doc = obj.__doc__ or ""
    return re.findall(r"\d+\.\s+__init__\((self[^)]*)\)", doc) or [
        match for match in re.findall(r"__init__\((self[^)]*)\)", doc)
    ]


def split_parameters(text: str) -> list[str]:
    """The comma-separated parameters of one signature, a comma inside brackets not a separator."""
    parameters: list[str] = []
    depth = 0
    current: list[str] = []
    for character in text:
        if character in "[(":
            depth += 1
        elif character in "])":
            depth -= 1
        if character == "," and depth == 0:
            parameters.append("".join(current).strip())
            current = []
        else:
            current.append(character)
    if current:
        parameters.append("".join(current).strip())
    return parameters


def parameters_of(obj, overload: int | None = None) -> list[tuple[str, object]]:
    """`(name, default)` of one overload's parameters, `self` left out; the default of one the docstring names is its text, and `REQUIRED` for one it does not.

    `overload` picks one numbered overload of the docstring; None takes the
    one plain signature, as `OfflineTts`'s own is.
    """
    signatures = overloads_of(obj.__init__)
    if overload is None:
        assert len(signatures) == 1, "expected one plain signature"
        text = signatures[0]
    else:
        assert len(signatures) >= overload + 1, "the overload is not in the docstring"
        text = signatures[overload]
    pinned: list[tuple[str, object]] = []
    for parameter in split_parameters(text):
        name, _, given = parameter.partition(" = ")
        if name.split(":")[0].strip() == "self":
            continue
        pinned.append((name.split(":")[0].strip(), given.strip() or REQUIRED))
    return pinned


@NEEDS_ENGINE
def test_the_installed_engine_is_version_2_0_4():
    assert sherpa_onnx.version == VERSION
    assert importlib.metadata.version("sherpa-onnx") == VERSION
    assert importlib.metadata.version("sherpa-onnx-core") == VERSION


@NEEDS_ENGINE
def test_offline_tts_takes_the_config_alone():
    assert parameters_of(OfflineTts) == [("config", REQUIRED)]


@NEEDS_ENGINE
def test_generate_has_the_overload_whose_parameters_are_text_sid_speed_and_callback():
    # `generate` is overloaded; the one the worker calls takes the text, a
    # speaker defaulting to 0, a speed defaulting to 1.0, and a callback
    # defaulting to no callback.
    doc = OfflineTts.generate.__doc__ or ""
    texts = re.findall(r"1\.\s+generate\(self[^)]*\)", doc)
    assert len(texts) == 1
    body = texts[0].split("generate(", 1)[1]
    # The match carries the call's own closing parenthesis; the parameters
    # end before it.
    body = body.removesuffix(")")
    parameters = split_parameters(body)[1:]  # `self` left out, as the others are
    names = [parameter.split(":")[0].strip() for parameter in parameters]
    assert names == ["text", "sid", "speed", "callback"]
    defaults = [parameter.partition(" = ")[2].strip() for parameter in parameters]
    assert defaults == ["", "0", "1.0", "None"]


@NEEDS_ENGINE
def test_offline_tts_config_takes_the_model_then_the_rules_in_that_order():
    # The second overload is the one with the fields; the first takes nothing.
    pinned = parameters_of(OfflineTtsConfig, overload=1)
    assert [name for name, _ in pinned] == [
        "model",
        "rule_fsts",
        "rule_fars",
        "max_num_sentences",
        "silence_scale",
    ]
    assert [default for _, default in pinned] == [
        REQUIRED,
        "''",
        "''",
        "1",
        "0.2",
    ]


@NEEDS_ENGINE
def test_offline_tts_model_config_takes_vits_first_and_the_three_settings_of_the_worker():
    pinned = parameters_of(OfflineTtsModelConfig, overload=1)
    assert [name for name, _ in pinned] == [
        "vits",
        "matcha",
        "kokoro",
        "zipvoice",
        "kitten",
        "pocket",
        "supertonic",
        "num_threads",
        "debug",
        "provider",
    ]
    by_name = dict(pinned)
    assert by_name["num_threads"] == "1"
    assert by_name["debug"] == "False"
    assert by_name["provider"] == "'cpu'"


@NEEDS_ENGINE
def test_offline_tts_vits_model_config_takes_model_lexicon_and_tokens_with_lexicon_defaulting_to_the_empty_string():
    pinned = parameters_of(OfflineTtsVitsModelConfig, overload=1)
    assert [name for name, _ in pinned][:3] == ["model", "lexicon", "tokens"]
    assert pinned[0] == ("model", REQUIRED)
    assert pinned[1] == ("lexicon", "''")
    assert pinned[2] == ("tokens", REQUIRED)


# ---- main(): the worker on a fake engine put in `sys.modules` ----
#
# The engine is real and its model files are the owner's download, so the
# tests put a fake `sherpa_onnx` in `sys.modules` for the test alone: `main`
# imports inside itself, and the import finds the fake, and no engine is
# ever built from the real package here. `main` runs in a thread over one
# end of a socketpair, and the test speaks the protocol over the other.

import base64
import json
import socket
import struct
import sys
import threading
import types

from memory_of_you.tts.protocol import configure_line, request_line
from memory_of_you.tts.settings import TtsSettings
from memory_of_you.tts.worker import main

RATE = 22050


class FakeGenerated:
    """What the fake engine's `generate` hands back: the samples the test set and the rate it names."""

    def __init__(self, samples: list[float], sample_rate: int) -> None:
        self.samples = samples
        self.sample_rate = sample_rate


class FakeTts:
    """The engine as a test scripts it: it records the config and each call, answers with what it was told, or raises."""

    built: ClassVar[list[object]] = []
    load_error: ClassVar[Exception | None] = None
    calls: ClassVar[list[tuple[str, int, float]]] = []
    samples: ClassVar[list[float]] = []
    error: ClassVar[Exception | None] = None
    rate = RATE

    def __init__(self, config: object) -> None:
        FakeTts.built.append(config)
        if FakeTts.load_error is not None:
            raise FakeTts.load_error
        self.sample_rate = RATE
        self.num_speakers = 1
        self.lang = "en-us"

    def generate(
        self, text: str, sid: int = 0, speed: float = 1.0, callback: object = None
    ) -> FakeGenerated:
        FakeTts.calls.append((text, sid, speed))
        if FakeTts.error is not None:
            raise FakeTts.error
        return FakeGenerated(list(FakeTts.samples), FakeTts.rate)


def fake_module() -> types.ModuleType:
    """A `sherpa_onnx` of the test's own: the four names the worker builds, each recording what it was given."""
    module = types.ModuleType("sherpa_onnx")

    class Vits:
        def __init__(self, *, model, lexicon, tokens) -> None:
            self.model = model
            self.lexicon = lexicon
            self.tokens = tokens

    class ModelConfig:
        def __init__(self, *, vits, num_threads, debug, provider) -> None:
            self.vits = vits
            self.num_threads = num_threads
            self.debug = debug
            self.provider = provider

    class Config:
        def __init__(self, *, model, rule_fsts) -> None:
            self.model = model
            self.rule_fsts = rule_fsts

    module.OfflineTtsVitsModelConfig = Vits
    module.OfflineTtsModelConfig = ModelConfig
    module.OfflineTtsConfig = Config
    module.OfflineTts = FakeTts
    return module


def reset_fake() -> None:
    FakeTts.built = []
    FakeTts.load_error = None
    FakeTts.calls = []
    FakeTts.samples = []
    FakeTts.error = None
    FakeTts.rate = RATE


def run_main(monkeypatch, child: socket.socket) -> tuple[threading.Thread, dict]:
    """`main` over the test's own descriptor, in a thread, with the fake module in `sys.modules`; the status it returns lands in `result`."""
    monkeypatch.setitem(sys.modules, "sherpa_onnx", fake_module())
    result: dict[str, int | None] = {}

    def run() -> None:
        result["status"] = main(child.fileno())

    thread = threading.Thread(target=run)
    thread.start()
    return thread, result


def read_reply(parent: socket.socket) -> dict:
    parent.settimeout(10)
    line = parent.makefile("rb").readline()
    assert line != b""
    return json.loads(line)


def started(
    parent: socket.socket, monkeypatch, child: socket.socket
) -> tuple[threading.Thread, dict]:
    """A worker started on the configuration line the parent sends, ready by the time it comes back."""
    thread, result = run_main(monkeypatch, child)
    parent.settimeout(10)
    parent.sendall(
        configure_line(
            TtsSettings(
                tts_model=Path("/voices/lessac.onnx"),
                tts_tokens=Path("/voices/tokens.txt"),
                tts_lexicon=Path("/voices/lexicon.txt"),
                tts_rule_fsts=Path("/voices/english_tn.fst"),
                tts_speaker=2,
                tts_threads=3,
            )
        )
    )
    return thread, result


def test_the_worker_builds_the_engine_from_its_first_line_and_answers_ready(
    monkeypatch, capfd
):
    reset_fake()
    parent, child = socket.socketpair()
    thread, result = None, None
    try:
        thread, result = started(parent, monkeypatch, child)
        ready = read_reply(parent)

        assert ready == {
            "ready": True,
            "sample_rate": RATE,
            "speakers": 1,
            "lang": "en-us",
        }
        (config,) = FakeTts.built
        vits = config.model.vits
        assert vits.model == "/voices/lessac.onnx"
        assert vits.lexicon == "/voices/lexicon.txt"
        assert vits.tokens == "/voices/tokens.txt"
        assert config.model.num_threads == 3
        assert config.model.debug is False
        assert config.model.provider == "cpu"
        assert config.rule_fsts == "/voices/english_tn.fst"
    finally:
        if thread is not None:
            parent.close()
            thread.join(timeout=10)
        child.close()
    assert result["status"] == 0
    assert capfd.readouterr().out == ""
    assert capfd.readouterr().err == ""


def test_a_request_is_answered_with_the_frames_the_engine_gave(monkeypatch):
    reset_fake()
    FakeTts.samples = [0.0, 1.0, -1.0, 0.5]
    parent, child = socket.socketpair()
    thread = None
    try:
        thread, _ = started(parent, monkeypatch, child)
        read_reply(parent)
        parent.sendall(request_line(1, "the answer's text\nwith a line in it"))

        reply = read_reply(parent)
        assert reply["id"] == 1
        assert reply["sample_rate"] == RATE
        assert base64.b64decode(reply["pcm16"]) == struct.pack(
            "<4h", 0, 32767, -32767, 16383
        )
        # The engine was given the text as it is, at the speaker the settings name.
        assert FakeTts.calls == [("the answer's text\nwith a line in it", 2, 1.0)]
    finally:
        if thread is not None:
            parent.close()
            thread.join(timeout=10)
        child.close()


def test_the_frames_are_held_at_both_ends(monkeypatch):
    reset_fake()
    FakeTts.samples = [2.0]
    parent, child = socket.socketpair()
    thread = None
    try:
        thread, _ = started(parent, monkeypatch, child)
        read_reply(parent)
        parent.sendall(request_line(1, "loud"))
        assert base64.b64decode(read_reply(parent)["pcm16"]) == struct.pack("<h", 32767)

        FakeTts.samples = [-2.0]
        parent.sendall(request_line(2, "louder"))
        assert base64.b64decode(read_reply(parent)["pcm16"]) == struct.pack(
            "<h", -32768
        )
    finally:
        if thread is not None:
            parent.close()
            thread.join(timeout=10)
        child.close()


def test_audio_with_no_sample_is_answered_empty_and_the_worker_goes_on(monkeypatch):
    reset_fake()
    FakeTts.samples = []
    parent, child = socket.socketpair()
    thread = None
    try:
        thread, _ = started(parent, monkeypatch, child)
        read_reply(parent)
        parent.sendall(request_line(1, "a word nothing converts"))
        assert read_reply(parent) == {"id": 1, "error": "EMPTY"}

        FakeTts.samples = [1.0]
        parent.sendall(request_line(2, "a word it says"))
        assert "pcm16" in read_reply(parent)
    finally:
        if thread is not None:
            parent.close()
            thread.join(timeout=10)
        child.close()


def test_an_exception_of_the_engine_is_answered_by_its_class_and_the_worker_goes_on(
    monkeypatch,
):
    reset_fake()
    FakeTts.error = RuntimeError("the voice broke")
    parent, child = socket.socketpair()
    thread = None
    try:
        thread, _ = started(parent, monkeypatch, child)
        read_reply(parent)
        parent.sendall(request_line(1, "one"))
        assert read_reply(parent) == {"id": 1, "error": "RuntimeError"}

        FakeTts.error = None
        FakeTts.samples = [0.0]
        parent.sendall(request_line(2, "two"))
        assert "pcm16" in read_reply(parent)
    finally:
        if thread is not None:
            parent.close()
            thread.join(timeout=10)
        child.close()


def test_a_failure_at_the_load_is_answered_not_ready_and_ends_the_worker(monkeypatch):
    reset_fake()
    FakeTts.load_error = RuntimeError("not the model it should be")
    parent, child = socket.socketpair()
    thread, result = None, None
    try:
        thread, result = run_main(monkeypatch, child)
        parent.settimeout(10)
        parent.sendall(configure_line(TtsSettings()))

        ready = read_reply(parent)
        assert ready["ready"] is False
        assert ready["error"].startswith("RuntimeError:")
    finally:
        if thread is not None:
            parent.close()
            thread.join(timeout=10)
        child.close()
    assert result["status"] == 1


def test_end_of_file_ends_the_worker_at_zero(monkeypatch):
    reset_fake()
    parent, child = socket.socketpair()
    thread, result = None, None
    try:
        thread, result = run_main(monkeypatch, child)
        parent.settimeout(10)
        parent.sendall(configure_line(TtsSettings()))
        read_reply(parent)
        parent.close()
        thread.join(timeout=10)
    finally:
        child.close()
    assert result["status"] == 0


def test_a_line_that_is_not_a_request_ends_the_worker_at_two(monkeypatch):
    reset_fake()
    parent, child = socket.socketpair()
    thread, result = None, None
    try:
        thread, result = started(parent, monkeypatch, child)
        read_reply(parent)
        parent.sendall(b'{"no": "id or text in it"}\n')
        thread.join(timeout=10)
    finally:
        parent.close()
        child.close()
    assert result["status"] == 2


def test_numpy_is_named_nowhere_in_the_package_and_the_engine_in_no_other_module():
    package = Path(__file__).parents[3] / "src" / "memory_of_you" / "tts"
    assert package.is_dir()
    for file in sorted(package.glob("*.py")):
        assert "numpy" not in file.read_text(encoding="utf-8"), file.name
        if file.name != "worker.py":
            assert "sherpa_onnx" not in file.read_text(encoding="utf-8"), file.name
