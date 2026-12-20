"""The answer engine: retrieve, ask, check the reply in code, retry once, or refuse."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import cast

from memory_of_you.ask.prompt import (
    BLOCK_SEPARATOR,
    SYSTEM_TEXT,
    AnswerDraft,
    user_message,
)
from memory_of_you.ask.settings import AskSettings
from memory_of_you.graph import Graph
from memory_of_you.ingest import ParsedEpisode, parse_body

EXCERPT_MAX_CHARS = 200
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


@dataclass(frozen=True, slots=True)
class Citation:
    chat_id: int
    chat_name: str | None
    message_id: int
    at: datetime | None  # timezone-aware UTC; None for a message without a time
    sender: str  # "me" for the owner's own messages
    excerpt: str  # the message text, cut at 200 characters


@dataclass(frozen=True, slots=True)
class Answer:
    is_refused: bool
    text: str
    citations: tuple[Citation, ...]  # empty when refused
    reason: RefusalReason | None  # set when refused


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


async def answer(question: str, graph: Graph, settings: AskSettings) -> Answer:
    """Answer `question` from the messages found for it, or refuse: a citation only ever names a message the model was shown."""
    asked = _checked_question(question, settings.question_max_chars)
    found = await graph.search(asked)
    if not found.episode_ids:
        return _refusal(RefusalReason.NOTHING_RETRIEVED)
    evidence = await read_evidence(
        graph, found.episode_ids, settings.evidence_max_chars
    )
    draft = await _ask(graph, evidence.bodies, asked, settings)
    if not draft.supported:
        raise NotImplementedError
    return _answered(draft, _citable(evidence), settings.max_citations)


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
    graph: Graph, bodies: Sequence[str], question: str, settings: AskSettings
) -> AnswerDraft:
    """Ask the model once: the system text, then the evidence followed by the question."""
    messages = [(SYSTEM, SYSTEM_TEXT), (USER, user_message(bodies, question))]
    reply = await graph.complete_json(
        messages,
        AnswerDraft,
        model=settings.answer_model,
        max_tokens=settings.answer_max_tokens,
    )
    return cast("AnswerDraft", reply)


def _citable(evidence: Evidence) -> dict[tuple[int, int], Citation]:
    """Each line of the evidence by the chat id and message id a reply names it by; a line shown twice can be cited once."""
    citable: dict[tuple[int, int], Citation] = {}
    for shown in evidence.episodes:
        name = shown.parsed.header.chat_name
        for line in shown.parsed.lines:
            citable.setdefault(
                (line.chat_id, line.message_id),
                Citation(
                    line.chat_id,
                    name,
                    line.message_id,
                    line.at,
                    line.sender,
                    line.text[:EXCERPT_MAX_CHARS],
                ),
            )
    return citable


def _answered(
    draft: AnswerDraft, citable: dict[tuple[int, int], Citation], max_citations: int
) -> Answer:
    """The answered result for a supported draft: its text, and each message it names cited once, at most `max_citations` of them."""
    named: dict[tuple[int, int], None] = {}
    for ref in draft.citations:
        named.setdefault((ref.chat_id, ref.message_id), None)
    if not named:
        raise NotImplementedError
    citations = tuple(citable[key] for key in list(named)[:max_citations])
    return Answer(False, draft.answer, citations, None)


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
