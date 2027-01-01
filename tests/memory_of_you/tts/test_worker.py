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

pytestmark = pytest.mark.skipif(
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


def test_the_installed_engine_is_version_2_0_4():
    assert sherpa_onnx.version == VERSION
    assert importlib.metadata.version("sherpa-onnx") == VERSION
    assert importlib.metadata.version("sherpa-onnx-core") == VERSION


def test_offline_tts_takes_the_config_alone():
    assert parameters_of(OfflineTts) == [("config", REQUIRED)]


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


def test_offline_tts_vits_model_config_takes_model_lexicon_and_tokens_with_lexicon_defaulting_to_the_empty_string():
    pinned = parameters_of(OfflineTtsVitsModelConfig, overload=1)
    assert [name for name, _ in pinned][:3] == ["model", "lexicon", "tokens"]
    assert pinned[0] == ("model", REQUIRED)
    assert pinned[1] == ("lexicon", "''")
    assert pinned[2] == ("tokens", REQUIRED)
