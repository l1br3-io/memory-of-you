"""The boundary of the graph package, checked by reading the source: Graphiti is imported there and nowhere else."""

import ast
import shutil
from pathlib import Path
from types import ModuleType

import memory_of_you
import memory_of_you.graph

# The package as it is imported, so the walk covers the code that runs.
PACKAGE = Path(memory_of_you.__file__).resolve().parent
GRAPH = "graph"
GRAPHITI = "graphiti_core"
# The names of the contract in SPEC-graph.md; a change here is a change to that.
CONTRACT = {
    "CloudCompleter",
    "CloudError",
    "EpisodeInput",
    "EpisodeRecord",
    "Fact",
    "Graph",
    "GraphError",
    "GraphHealth",
    "GraphWithCloud",
    "GraphSettings",
    "Retrieved",
    "open_graph",
}


def imports_graphiti(path: Path) -> bool:
    """Whether the file imports Graphiti, by either import form.

    A comment or a docstring that names it does not count.
    """
    for node in ast.walk(
        ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    ):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [] if node.level else [node.module or ""]
        else:
            continue
        if any(name == GRAPHITI or name.startswith(GRAPHITI + ".") for name in names):
            return True
    return False


def importers(root: Path) -> set[Path]:
    """Every `.py` file under `root` that imports Graphiti."""
    return {path for path in sorted(root.rglob("*.py")) if imports_graphiti(path)}


def offenders(root: Path) -> list[Path]:
    """The files under `root` that import Graphiti from outside the graph package."""
    return sorted(
        path for path in importers(root) if path.relative_to(root).parts[0] != GRAPH
    )


def test_only_the_graph_package_imports_graphiti():
    # A walk that found nothing would pass for the wrong reason, so the one
    # importer that is known has to be in it.
    assert PACKAGE / GRAPH / "wrapper.py" in importers(PACKAGE)

    assert offenders(PACKAGE) == []


def test_a_break_outside_the_graph_package_is_reported(tmp_path):
    # The real tree, copied, with one import added where it must never be.
    copy = tmp_path / "src"
    shutil.copytree(PACKAGE, copy)
    planted = copy / "settings.py"
    planted.write_text(
        planted.read_text(encoding="utf-8") + "\nfrom graphiti_core import Graphiti\n",
        encoding="utf-8",
    )

    assert offenders(copy) == [planted]


def test_every_import_form_counts_and_nothing_else_does(tmp_path):
    def planted_at(relative: str, source: str) -> Path:
        path = tmp_path / "tree" / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        return path

    plain = planted_at("ask/__init__.py", "import graphiti_core\n")
    member = planted_at("ask/engine.py", "from graphiti_core import Graphiti\n")
    nested = planted_at(
        "ask/inner/driver.py",
        "from graphiti_core.driver.relate_driver import (\n    RelateDriver,\n)\n",
    )
    aliased = planted_at("ask/alias.py", "import graphiti_core.driver as driver\n")
    inside = planted_at("graph/wrapper.py", "from graphiti_core import Graphiti\n")

    assert importers(tmp_path / "tree") == {
        plain,
        member,
        nested,
        aliased,
        inside,
    }
    assert set(offenders(tmp_path / "tree")) == {plain, member, nested, aliased}


def test_a_mention_in_a_comment_or_a_docstring_is_not_an_import(tmp_path):
    # The last line names a package whose name only starts like Graphiti's.
    talker = tmp_path / "talk.py"
    talker.write_text(
        '"""Graphiti is reached through graphiti_core, never from here."""\n'
        "# from graphiti_core import Graphiti\n"
        "import graphiti\n",
        encoding="utf-8",
    )

    assert imports_graphiti(talker) is False


def test_the_package_hands_out_the_contract_and_nothing_of_graphiti():
    package = memory_of_you.graph

    assert set(package.__all__) == CONTRACT
    for name in package.__all__:
        assert hasattr(package, name), name
    for name, value in vars(package).items():
        if name.startswith("_"):
            continue
        if isinstance(value, ModuleType):
            home = value.__name__
        else:
            home = getattr(value, "__module__", None) or type(value).__module__
        assert home.startswith("memory_of_you"), (name, home)
