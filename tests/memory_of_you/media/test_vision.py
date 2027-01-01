"""A photo to a description (SPEC-telegram-media.md, Task 7): the request's shape on a fake transport, the client built as the contract has it, and every failure of the call leaving the photo `model`.

Ollama is never needed: the transport is an `httpx2.MockTransport` a test
answers with, and no request is sent anywhere.
"""

import asyncio
import base64
import json
from os import environ

import httpx2
import pytest
from openai import DefaultAsyncHttpxClient

from memory_of_you.media import Left
from memory_of_you.media.settings import MediaSettings
from memory_of_you.media.vision import PROMPT, PROMPT_VERSION, ollama

# A photo whose first bytes are JPEG's and whose rest is a script: bytes for
# the model alone, and never run.
IMAGE = b"\xff\xd8\xff" + b"# a script, never run\n" * 4
MODEL = "qwen3-vl:4b-instruct-q4_K_M"


class Answering:
    """An `httpx2.MockTransport` that keeps each request and answers as told: a 200 carries `content`, any other status carries an error body, `fail` is raised instead of an answer."""

    def __init__(
        self, status: int = 200, content: object = "a photo of a door", fail=None
    ) -> None:
        self.requests: list[httpx2.Request] = []
        self.status = status
        self.content = content
        self.fail = fail
        self.transport = httpx2.MockTransport(self._answer)

    def _answer(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if self.fail is not None:
            raise self.fail
        if self.status == 200:
            body = {"choices": [{"message": {"content": self.content}}]}
        else:
            body = {"error": {"message": "the provider's own words"}}
        return httpx2.Response(self.status, json=body)

    def body(self, index: int = 0) -> dict:
        return json.loads(self.requests[index].content)


@pytest.fixture(autouse=True)
def no_moy_variables(monkeypatch):
    """No MOY_* variable leaks in from the shell."""
    for name in list(environ):
        if name.startswith("MOY_"):
            monkeypatch.delenv(name)


def _built(tmp_path, monkeypatch, fake=None, **media):
    """The describer as `ollama` builds it, the transport swapped for the fake's when there is one."""
    settings = MediaSettings(data_dir=tmp_path, media_vision_model=MODEL, **media)
    if fake is not None:
        real = DefaultAsyncHttpxClient

        def with_fake(**kwargs):
            kwargs["transport"] = fake.transport
            return real(**kwargs)

        monkeypatch.setattr(
            "memory_of_you.media.vision.DefaultAsyncHttpxClient", with_fake
        )
    return settings, ollama(settings)


def test_the_version_is_the_string_the_contract_names():
    assert PROMPT_VERSION == "1"


def test_the_client_is_built_as_the_contract_has_it(tmp_path):
    settings, built = _built(tmp_path, None)

    assert built._client.api_key == "ollama"
    assert str(built._client.base_url).rstrip("/") == f"{settings.ollama_url}/v1"
    assert built._client.max_retries == 0
    assert built._client.timeout == 120.0
    http = built._client._client
    assert http._trust_env is False
    assert http.follow_redirects is False


def test_one_call_of_the_shape_the_contract_has(tmp_path, monkeypatch):
    fake = Answering(content="A door, seen from outside.")
    _, describer = _built(tmp_path, monkeypatch, fake)

    description = asyncio.run(describer.describe(IMAGE, "image/jpeg"))

    assert description == "A door, seen from outside."
    assert len(fake.requests) == 1
    body = fake.body()
    assert body["model"] == MODEL
    assert body["temperature"] == 0
    assert body["max_tokens"] == 120
    message = body["messages"][0]
    assert message["role"] == "user"
    assert message["content"][0] == {"type": "text", "text": PROMPT}
    part = message["content"][1]
    assert part["type"] == "image_url"
    assert part["image_url"]["url"] == (
        f"data:image/jpeg;base64,{base64.b64encode(IMAGE).decode('ascii')}"
    )


def test_the_script_in_a_photo_is_bytes_for_the_model_alone(tmp_path, monkeypatch):
    fake = Answering()
    _, describer = _built(tmp_path, monkeypatch, fake)

    asyncio.run(describer.describe(IMAGE, "image/jpeg"))

    sent = fake.requests[0].content
    assert b"a script, never run" not in sent  # it travels as base64, never as text


def test_a_proxy_variable_reaches_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")
    monkeypatch.setenv("https_proxy", "http://127.0.0.1:9")
    fake = Answering()
    _, built = _built(tmp_path, monkeypatch, fake)

    assert built._client._client._trust_env is False

    asyncio.run(built.describe(IMAGE, "image/jpeg"))
    assert len(fake.requests) == 1  # answered by the transport, proxied by nothing


@pytest.mark.parametrize("status", [302, 404])
def test_a_reply_that_is_no_answer_leaves_the_photo_model(
    tmp_path, monkeypatch, status
):
    fake = Answering(status=status)
    _, describer = _built(tmp_path, monkeypatch, fake)

    with pytest.raises(Left) as raised:
        asyncio.run(describer.describe(IMAGE, "image/jpeg"))

    assert raised.value.reason == "model"
    # A 302 is answered, never followed.
    assert len(fake.requests) == 1


def test_an_error_of_the_call_leaves_the_photo_model(tmp_path, monkeypatch):
    fake = Answering(fail=RuntimeError("the call failed"))
    _, describer = _built(tmp_path, monkeypatch, fake)

    with pytest.raises(Left) as raised:
        asyncio.run(describer.describe(IMAGE, "image/jpeg"))

    assert raised.value.reason == "model"


def test_an_answer_that_tidies_to_nothing_leaves_the_photo_model(tmp_path, monkeypatch):
    fake = Answering(content="  \r\n \x07")
    _, describer = _built(tmp_path, monkeypatch, fake)

    with pytest.raises(Left) as raised:
        asyncio.run(describer.describe(IMAGE, "image/jpeg"))

    assert raised.value.reason == "model"


def test_an_answer_that_is_a_list_of_parts_leaves_the_photo_model(
    tmp_path, monkeypatch
):
    fake = Answering(content=["a part", "another part"])
    _, describer = _built(tmp_path, monkeypatch, fake)

    with pytest.raises(Left) as raised:
        asyncio.run(describer.describe(IMAGE, "image/jpeg"))

    assert raised.value.reason == "model"


def test_the_answer_is_tidied_to_one_line(tmp_path, monkeypatch):
    fake = Answering(content="one\r\ntwo\nthree   words")
    _, describer = _built(tmp_path, monkeypatch, fake)

    description = asyncio.run(describer.describe(IMAGE, "image/jpeg"))

    assert description == "one two three words"


def test_a_long_answer_is_cut_to_600_at_a_words_end(tmp_path, monkeypatch):
    fake = Answering(content="word " * 200)
    _, describer = _built(tmp_path, monkeypatch, fake)

    description = asyncio.run(describer.describe(IMAGE, "image/jpeg"))

    assert description == " ".join(["word"] * 120)
    assert len(description) == 599
