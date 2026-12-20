"""The ask settings: which model answers, and the bounds on a question, its evidence, its answer and its time."""

from memory_of_you.graph.settings import GraphSettings


class AskSettings(GraphSettings):
    answer_model: str | None = None  # None means the graph's llm_model
    question_max_chars: int = 500
    evidence_max_chars: int = 6000  # well under a 4096 token window
    answer_max_tokens: int = 1024
    max_answer_chars: int = 2000
    max_citations: int = 10
    answer_timeout_seconds: float = 120.0
