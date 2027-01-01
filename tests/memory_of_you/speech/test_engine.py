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
