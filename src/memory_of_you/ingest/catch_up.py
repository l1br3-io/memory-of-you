"""The split of one chat into what a catch-up sends: the stretches of its stream that the graph does not hold yet. Pure: it reads ids alone, no journal, no graph and no setting."""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from memory_of_you.telegram_export.model import Message


@dataclass(frozen=True, slots=True)
class Run:
    """One stretch of uncovered messages, next to each other in the stream."""

    start: int  # the ordinal of messages[0] in the stream it was cut from
    messages: tuple[
        Message, ...
    ]  # uncovered messages, next to each other in the stream


@dataclass(frozen=True, slots=True)
class Uncovered:
    """What one chat's split says: its new stretches, and how its messages sit against the graph."""

    runs: tuple[Run, ...]
    covered_here: int  # messages of this chat that both the graph and this export hold
    gone: int  # messages of this chat that the graph holds and this export does not


def split_chat(messages: Sequence[Message], covered: Counter[int]) -> Uncovered:
    """Walk the stream once and cut it where it is covered: a message is covered when it is the k-th of its id and `covered` holds at least k of that id. The stretches of uncovered messages come back in order, each with the ordinal of its first message in the stream it was cut from. The `Counter` given is not changed."""
    seen: Counter[int] = Counter()
    runs: list[Run] = []
    stretch: list[Message] = []
    start = 0
    for ordinal, message in enumerate(messages):
        seen[message.id] += 1
        if covered[message.id] >= seen[message.id]:
            if stretch:
                runs.append(Run(start, tuple(stretch)))
                stretch = []
        elif not stretch:
            start = ordinal
            stretch = [message]
        else:
            stretch.append(message)
    if stretch:
        runs.append(Run(start, tuple(stretch)))
    covered_here = sum(min(number, covered[id_]) for id_, number in seen.items())
    gone = sum(max(0, number - seen[id_]) for id_, number in covered.items())
    return Uncovered(tuple(runs), covered_here, gone)
