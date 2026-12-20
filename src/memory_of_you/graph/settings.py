"""The graph settings: where the graph lives, and which Ollama models serve it."""

from pathlib import Path
from typing import Literal

from memory_of_you.settings import AppSettings

GRAPH_FILE_NAME = "graph.rl"


class GraphSettings(AppSettings):
    graph_path: Path | None = None
    llm_model: str = "deepseek-r1:7b"
    embedding_model: str = "nomic-embed-text"
    embedding_dim: int = 768
    structured_output_mode: Literal["json_schema", "json_object"] = "json_schema"
    llm_timeout_seconds: float = 600.0
    llm_max_retries: int = 0  # the ingest journal does the retrying
    group_id: str = "telegram"
    fact_limit: int = 10
    episode_limit: int = 20

    @property
    def graph_file(self) -> Path:
        """The file the graph lives in: the configured path, or graph.rl in the data directory."""
        if self.graph_path is not None:
            return self.graph_path
        return self.data_dir / GRAPH_FILE_NAME
