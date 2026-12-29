"""The answer engine: retrieve, ask, check the reply in code, retry once, or refuse."""

import asyncio
import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import cast

from memory_of_you.ask.prompt import (
    BLANK_ANSWER,
    BLOCK_SEPARATOR,
    NO_CITATION,
    SOURCED_NO_CITATION,
    TOO_LONG_ANSWER,
    AnswerDraft,
    CitationRef,
    SourcedAnswerDraft,
    SourcedCitationRef,
    sourced_system_text,
    system_text,
    user_message,
)
from memory_of_you.ask.settings import AskSettings
from memory_of_you.errors import MoyError
from memory_of_you.graph import Graph, GraphError
from memory_of_you.ingest import TELEGRAM_ID, ParsedEpisode, parse_body

LOGGER = logging.getLogger(__name__)
ANSWER_FAILED = "ANSWER_FAILED"
TIMEOUT_MESSAGE = "The question was not answered in time."
EXCERPT_MAX_CHARS = 200
MAX_ASKS = 2  # the first ask and one corrective retry
SYSTEM = "system"
USER = "user"


class RefusalReason(StrEnum):
    """Why no answer is shown."""

    NOTHING_RETRIEVED = "NOTHING_RETRIEVED"
    NOT_IN_HISTORY = "NOT_IN_HISTORY"
    INVALID_MODEL_OUTPUT = "INVALID_MODEL_OUTPUT"


# Written in this module, never by the model: one fixed text for each reason.
REFUSAL_TEXT = {
    RefusalReason.NOTHING_RETRIEVED: "Nothing in your history matches this question.",
    RefusalReason.NOT_IN_HISTORY: "Your history does not contain an answer to this.",
    RefusalReason.INVALID_MODEL_OUTPUT: (
        "No reply from the model could be checked against your messages, "
        "so no answer is shown."
    ),
}


class AskTimeout(Exception):
    """The call ran out of its `answer_timeout_seconds`; nothing partial is returned."""


class AskError(MoyError):
    """Answering failed for a reason that is neither the graph's nor a refusal."""


@dataclass(frozen=True, slots=True)
class Citation:
    chat_id: int
    chat_name: str | None
    message_id: int
    at: datetime | None  # timezone-aware UTC; None for a message without a time
    sender: str  # "me" for the owner's own messages
    excerpt: str  # the message text, cut at 200 characters
    source: str = TELEGRAM_ID  # read from the episode body, never from the reply


@dataclass(frozen=True, slots=True)
class Answer:
    is_refused: bool
    text: str
    citations: tuple[Citation, ...]  # empty when refused
    reason: RefusalReason | None  # set when refused


# What a reply may be: today's model, or the one that names a source with each citation.
Draft = AnswerDraft | SourcedAnswerDraft


@dataclass(frozen=True, slots=True)
class ShownEpisode:
    """One episode as the model is shown it: its body, and that body read back into lines."""

    body: str
    parsed: ParsedEpisode


@dataclass(frozen=True, slots=True)
class Evidence:
    """The episodes the model may be shown, in rank order."""

    episodes: tuple[ShownEpisode, ...]
    skipped: int  # bodies that did not parse

    @property
    def bodies(self) -> tuple[str, ...]:
        """The bodies, in the order they are shown."""
        return tuple(shown.body for shown in self.episodes)

    @property
    def line_count(self) -> int:
        """How many message lines the bodies hold."""
        return sum(len(shown.parsed.lines) for shown in self.episodes)


@dataclass(slots=True)
class _Counts:
    """What one call did so far, in numbers: the only thing about it that is logged."""

    episodes: int = 0  # shown to the model
    lines: int = 0  # shown to the model
    skipped: int = 0  # bodies that did not parse
    asks: int = 0  # calls made to the model


async def answer(question: str, graph: Graph, settings: AskSettings) -> Answer:
    """Answer `question` from the messages found for it, or refuse, within `answer_timeout_seconds`: a citation only ever names a message the model was shown."""
    asked = _checked_question(question, settings.question_max_chars)
    started = time.perf_counter()
    counts = _Counts()
    event = "unfinished"
    result: Answer | None = None
    code: str | None = None
    try:
        async with asyncio.timeout(settings.answer_timeout_seconds):
            result = await _answer(asked, graph, settings, counts)
    except TimeoutError:
        event, failure = "timed_out", AskTimeout(TIMEOUT_MESSAGE)
    except GraphError as error:
        # The graph's own error, code and all: the API tells an unreachable Ollama by it.
        event, code = "graph_error", error.code
        raise
    except Exception as error:  # noqa: BLE001
        # Whatever it is, it is neither the graph's own error nor the time running out:
        # it becomes AskError, built here and raised after the except block so that
        # nothing of the original is chained to it.
        event, failure, code = "failed", _ask_error(error), ANSWER_FAILED
    else:
        event = "refused" if result.is_refused else "answered"
        return result
    finally:
        _log(event, asked, counts, result, code, time.perf_counter() - started)
    raise failure


async def _answer(
    asked: str, graph: Graph, settings: AskSettings, counts: _Counts
) -> Answer:
    """Retrieve, read the evidence and ask until a reply holds up or the one retry is spent; what was done goes into `counts`."""
    found = await graph.search(asked)
    if not found.episode_ids:
        return _refusal(RefusalReason.NOTHING_RETRIEVED)
    evidence = await read_evidence(
        graph, found.episode_ids, settings.evidence_max_chars
    )
    counts.episodes = len(evidence.episodes)
    counts.lines = evidence.line_count
    counts.skipped = evidence.skipped
    citable = _citable(evidence)
    # Chosen once, by the evidence: any episode of another source makes it the other ask.
    sourced = any(
        shown.parsed.header.source != TELEGRAM_ID for shown in evidence.episodes
    )
    text = sourced_system_text if sourced else system_text
    model: type[Draft] = SourcedAnswerDraft if sourced else AnswerDraft
    added: str | None = None
    for _ in range(MAX_ASKS):
        counts.asks += 1
        draft = await _ask(graph, evidence.bodies, asked, settings, added, text, model)
        if not draft.supported:
            return _refusal(RefusalReason.NOT_IN_HISTORY)
        citations = _citations(draft, citable, settings.max_citations)
        problems = _problems(draft, citations, settings.max_answer_chars)
        if not problems:
            return Answer(False, draft.answer.strip(), citations, None)
        added = " ".join(problems)
    return _refusal(RefusalReason.INVALID_MODEL_OUTPUT)


async def read_evidence(graph: Graph, uuids: Sequence[str], max_chars: int) -> Evidence:
    """The episodes behind `uuids`, in that order, until the next would not fit `max_chars`; the first always goes in, and a body that does not parse is skipped and counted."""
    by_uuid = {record.uuid: record for record in await graph.get_episodes(uuids)}
    shown: list[ShownEpisode] = []
    skipped = 0
    used = 0
    for uuid in uuids:
        record = by_uuid.get(uuid)
        if record is None:
            continue
        try:
            parsed = parse_body(record.content)
        except ValueError:
            skipped += 1
            continue
        size = len(record.content) + (len(BLOCK_SEPARATOR) if shown else 0)
        if shown and used + size > max_chars:
            break
        shown.append(ShownEpisode(record.content, parsed))
        used += size
    return Evidence(tuple(shown), skipped)


async def _ask(
    graph: Graph,
    bodies: Sequence[str],
    question: str,
    settings: AskSettings,
    added: str | None,
    text: Callable[[str | None], str],
    model: type[Draft],
) -> Draft:
    """Ask the model once: the system text, with the line naming the last reply's problem under it when there is one, then the evidence followed by the question."""
    messages = [
        (SYSTEM, text(added)),
        (USER, user_message(bodies, question)),
    ]
    reply = await graph.complete_json(
        messages,
        model,
        model=settings.answer_model,
        max_tokens=settings.answer_max_tokens,
    )
    return cast("Draft", reply)


def _citable(evidence: Evidence) -> dict[tuple[str, int, int], Citation]:
    """Each line of the evidence by its source and the chat id and message id a reply names it by; a line shown twice can be cited once."""
    citable: dict[tuple[str, int, int], Citation] = {}
    for shown in evidence.episodes:
        header = shown.parsed.header
        for line in shown.parsed.lines:
            citable.setdefault(
                (header.source, line.chat_id, line.message_id),
                Citation(
                    line.chat_id,
                    header.chat_name,
                    line.message_id,
                    line.at,
                    line.sender,
                    line.text[:EXCERPT_MAX_CHARS],
                    header.source,
                ),
            )
    return citable


def _citations(
    draft: Draft, citable: dict[tuple[str, int, int], Citation], max_citations: int
) -> tuple[Citation, ...]:
    """The evidence lines the draft names, in its order, each once and at most `max_citations`; a name that is no evidence line is left out."""
    kept: dict[tuple[str, int, int], Citation] = {}
    for ref in draft.citations:
        key = (_named_source(ref), ref.chat_id, ref.message_id)
        line = citable.get(key)
        if line is not None:
            kept.setdefault(key, line)
    return tuple(list(kept.values())[:max_citations])


def _problems(
    draft: Draft, citations: tuple[Citation, ...], max_chars: int
) -> list[str]:
    """Why a supported draft cannot be shown, in the spec's order; empty when it can."""
    problems: list[str] = []
    if not citations:
        no_citation = (
            SOURCED_NO_CITATION
            if isinstance(draft, SourcedAnswerDraft)
            else NO_CITATION
        )
        problems.append(no_citation)
    text = draft.answer.strip()
    if not text:
        problems.append(BLANK_ANSWER)
    elif len(text) > max_chars:
        problems.append(TOO_LONG_ANSWER.format(max_chars=max_chars))
    return problems


def _named_source(ref: CitationRef | SourcedCitationRef) -> str:
    """The source a ref names: the one it gives, else Telegram's, as a line without the marker is Telegram's."""
    given = ref.source if isinstance(ref, SourcedCitationRef) else None
    return given or TELEGRAM_ID


def _checked_question(question: str, max_chars: int) -> str:
    """`question` trimmed; blank or longer than `max_chars` raises `ValueError`."""
    asked = question.strip()
    if not 1 <= len(asked) <= max_chars:
        raise ValueError(
            f"The question must be 1 to {max_chars} characters after trimming"
        )
    return asked


def _refusal(reason: RefusalReason) -> Answer:
    """The refused answer for `reason`: its fixed text, and no citation."""
    return Answer(True, REFUSAL_TEXT[reason], (), reason)


def _ask_error(error: Exception) -> AskError:
    """The error for an exception that is neither the graph's nor a timeout, named by the exception's class and nothing else."""
    return AskError(
        ANSWER_FAILED,
        f"Answering the question failed ({type(error).__name__}).",
        type(error).__name__,
    )


def _log(
    event: str,
    asked: str,
    counts: _Counts,
    result: Answer | None,
    code: str | None,
    seconds: float,
) -> None:
    """One record for an ended call: counts, the refusal reason or the error code, and the duration; never a text that went through the call."""
    named: list[tuple[str, object]] = [
        ("question_chars", len(asked)),
        ("episodes", counts.episodes),
        ("lines", counts.lines),
        ("skipped", counts.skipped),
        ("asks", counts.asks),
        ("citations", len(result.citations) if result is not None else 0),
    ]
    if result is not None and result.reason is not None:
        named.append(("reason", result.reason))
    if code is not None:
        named.append(("code", code))
    named.append(("seconds", f"{seconds:.3f}"))
    line = " ".join(f"{name}={value}" for name, value in named)
    # A call that failed is a warning; an answer or a refusal is news.
    LOGGER.log(logging.WARNING if code else logging.INFO, "ask.%s %s", event, line)
