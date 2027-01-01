"""Premise 1: the installed engine is the one this module was read against.

No recognizer is built here and no model file is opened: the pin reads the
installed package's version and the signature of the factory the module
would call. A disagreement stops the build at the checkpoint after Task 1,
because the spec was read against 2.0.4 and must be read again against
whatever was installed.
"""

import importlib.metadata
import inspect

import sherpa_onnx
from sherpa_onnx import OfflineRecognizer

VERSION = "2.0.4"

# The seventeen parameters of `from_whisper`, each with the default it
# carries, in order (corrected 2027-01-01: the pin first listed eight with
# `provider` eighth; the installed wheel has `debug` there, as the v2.0.4 tag
# does, with nine more defaulted after). The first three take no default.
FACTORY_PARAMETERS = [
    ("encoder", inspect.Parameter.empty),
    ("decoder", inspect.Parameter.empty),
    ("tokens", inspect.Parameter.empty),
    ("language", "en"),
    ("task", "transcribe"),
    ("num_threads", 1),
    ("decoding_method", "greedy_search"),
    ("debug", False),
    ("provider", "cpu"),
    ("tail_paddings", -1),
    ("enable_token_timestamps", False),
    ("enable_segment_timestamps", False),
    ("rule_fsts", ""),
    ("rule_fars", ""),
    ("hr_dict_dir", ""),
    ("hr_rule_fsts", ""),
    ("hr_lexicon", ""),
]


def test_the_installed_engine_is_version_2_0_4():
    assert sherpa_onnx.version == VERSION
    assert importlib.metadata.version("sherpa-onnx") == VERSION
    assert importlib.metadata.version("sherpa-onnx-core") == VERSION


def test_from_whisper_has_the_seventeen_parameters_the_pin_names_in_order():
    signature = inspect.signature(OfflineRecognizer.from_whisper)
    pinned = [
        (parameter.name, parameter.default)
        for parameter in signature.parameters.values()
    ]
    assert pinned == FACTORY_PARAMETERS


# ---- whisper(): the factory, grounded on a fake module ----
#
# The engine is real and its model files are the owner's download, so the
# tests put a fake `sherpa_onnx` in `sys.modules` for the test alone: the
# factory imports inside itself, and the import finds the fake, and no
# recognizer is ever built from the real package here.


import sys
import types
from pathlib import Path

import pytest

from memory_of_you.speech.audio import SAMPLE_RATE
from memory_of_you.speech.engine import RecognizerFactory, whisper
from memory_of_you.speech.settings import SpeechSettings


class FakeStream:
    """The stream as the engine hands it out: it keeps what it was given."""

    def __init__(self) -> None:
        self.accepted: tuple[int, object] | None = None
        self.decoded = False
        self.result = types.SimpleNamespace(text="the transcript")

    def accept_waveform(self, sample_rate: int, samples: object) -> None:
        self.accepted = (sample_rate, samples)


class FakeRecognizer:
    """The recognizer `from_whisper` hands back: the stream, the decode, and the failure a test scripts."""

    def __init__(self, module: "FakeModule") -> None:
        self._module = module

    def create_stream(self) -> FakeStream:
        if self._module.error is not None:
            raise self._module.error
        return self._module.stream

    def decode_stream(self, stream: FakeStream) -> None:
        stream.decoded = True


class FakeModule:
    """`sherpa_onnx` as the factory reads it: the call recorded, the recognizer handed out."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.stream = FakeStream()
        self.error: Exception | None = None
        self.recognizer = FakeRecognizer(self)
        self.OfflineRecognizer = self._OfflineRecognizer(self)

    class _OfflineRecognizer:
        def __init__(self, module: "FakeModule") -> None:
            self._module = module

        def from_whisper(self, **kwargs) -> object:
            self._module.calls.append(kwargs)
            return self._module.recognizer


@pytest.fixture
def fake_sherpa(monkeypatch):
    """The fake module in `sys.modules` for the test alone, gone after it."""
    fake = FakeModule()
    monkeypatch.setitem(sys.modules, "sherpa_onnx", fake)
    return fake


THE_FILES = SpeechSettings(
    speech_encoder=Path("/models/base-encoder.int8.onnx"),
    speech_decoder=Path("/models/base-decoder.int8.onnx"),
    speech_tokens=Path("/models/base-tokens.txt"),
)


def test_the_factory_builds_the_recognizer_from_the_three_files_and_the_settings(
    fake_sherpa,
):
    settings = SpeechSettings(
        speech_encoder=THE_FILES.speech_encoder,
        speech_decoder=THE_FILES.speech_decoder,
        speech_tokens=THE_FILES.speech_tokens,
        speech_language="de",
        speech_threads=3,
    )

    recognizer = whisper(settings)

    assert fake_sherpa.calls == [
        {
            "encoder": "/models/base-encoder.int8.onnx",
            "decoder": "/models/base-decoder.int8.onnx",
            "tokens": "/models/base-tokens.txt",
            "language": "de",
            "num_threads": 3,
        }
    ]
    assert recognizer is not None


def test_with_the_defaults_the_factory_leaves_the_language_to_the_model(fake_sherpa):
    whisper(THE_FILES)

    assert fake_sherpa.calls == [
        {
            "encoder": "/models/base-encoder.int8.onnx",
            "decoder": "/models/base-decoder.int8.onnx",
            "tokens": "/models/base-tokens.txt",
            "language": "",
            "num_threads": 4,
        }
    ]


def test_what_the_factory_returns_has_a_decode_that_runs_the_stream(fake_sherpa):
    recognizer = whisper(THE_FILES)
    samples = [0.5, -0.5, 0.25]

    text = recognizer.decode(samples)

    stream = fake_sherpa.stream
    assert stream.accepted == (SAMPLE_RATE, samples)
    assert stream.decoded is True
    assert text == "the transcript"


def test_what_the_engine_raises_rises_as_it_is(fake_sherpa):
    fake_sherpa.error = RuntimeError("not a whisper export at all")
    recognizer = whisper(THE_FILES)

    with pytest.raises(RuntimeError, match="not a whisper export"):
        recognizer.decode([0.0])


def test_the_fake_module_is_in_sys_modules_for_the_test_alone(fake_sherpa):
    assert sys.modules["sherpa_onnx"] is fake_sherpa


def test_the_factory_passes_the_five_names_and_nothing_else(fake_sherpa):
    # The five names and nothing else: task, decoding_method and provider
    # stay at the engine's own defaults, whatever they are.
    whisper(THE_FILES)

    assert set(fake_sherpa.calls[0]) == {
        "encoder",
        "decoder",
        "tokens",
        "language",
        "num_threads",
    }


def test_whisper_fits_the_factory_type_the_transcriber_takes(fake_sherpa):
    # The factory a test hands to the Transcriber in place of the real one:
    # settings in, a recognizer with a decode out.
    factory: RecognizerFactory = whisper

    assert factory(THE_FILES) is not None
