"""The Ollama check: whether Ollama answers, and which requested models it lacks."""

from collections.abc import Sequence
from dataclasses import dataclass

import httpx

from memory_of_you.settings import AppSettings

VERSION_PATH = "/api/version"
TAGS_PATH = "/api/tags"
TIMEOUT = httpx.Timeout(5.0)


@dataclass(frozen=True, slots=True)
class OllamaStatus:
    """What one Ollama check found.

    A requested model is in `missing_models` when no installed name equals it
    or equals it with `:latest` appended. When Ollama is unreachable, every
    requested model is missing.
    """

    is_reachable: bool
    version: str | None
    installed_models: frozenset[str]
    missing_models: tuple[str, ...]


def check_ollama(
    settings: AppSettings,
    models: Sequence[str] = (),
    *,
    transport: httpx.BaseTransport | None = None,
) -> OllamaStatus:
    """Ask Ollama for its version and its models, five seconds per call; never raise.

    Ollama is reachable only when both answers are well-formed 2xx answers.
    `transport` replaces the network, so a test can answer in Ollama's place.
    """
    try:
        with httpx.Client(
            base_url=settings.ollama_url, timeout=TIMEOUT, transport=transport
        ) as client:
            version = _version_of(_answered(client, VERSION_PATH))
            installed = _names_of(_answered(client, TAGS_PATH))
    except (httpx.HTTPError, httpx.InvalidURL, ValueError):
        # No answer, an answer that is not 2xx, or bytes that are not JSON.
        version = installed = None
    if version is None or installed is None:
        return OllamaStatus(False, None, frozenset(), tuple(models))
    missing = tuple(name for name in models if not _matches(name, installed))
    return OllamaStatus(True, version, installed, missing)


def _answered(client: httpx.Client, path: str) -> object:
    """Return the JSON of one 2xx answer; a failed call raises."""
    response = client.get(path)
    response.raise_for_status()
    return response.json()


def _version_of(answer: object) -> str | None:
    """Return the version of a well-formed `/api/version` answer, else None."""
    if isinstance(answer, dict) and isinstance(answer.get("version"), str):
        return answer["version"]
    return None


def _names_of(answer: object) -> frozenset[str] | None:
    """Return the model names of a well-formed `/api/tags` answer, else None."""
    if not isinstance(answer, dict) or not isinstance(answer.get("models"), list):
        return None
    names = []
    for entry in answer["models"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
            return None
        names.append(entry["name"])
    return frozenset(names)


def _matches(name: str, installed: frozenset[str]) -> bool:
    return name in installed or f"{name}:latest" in installed
