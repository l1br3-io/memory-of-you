"""Tests for the --filter option the root conftest defines, which `just test` assumes."""

from pathlib import Path

import pytest

ROOT_CONFTEST = (Path(__file__).resolve().parents[2] / "conftest.py").read_text()

pytest_plugins = "pytester"

TEST_X = """
import pytest


def test_y():
    pass


def test_z():
    pass


@pytest.mark.parametrize("n", [1, 2])
def test_p(n):
    pass
"""

TEST_SETTINGS = """
def test_default():
    pass
"""

GRAPH_TEST_X = """
def test_y():
    pass
"""

X_Y = "tests/memory_of_you/test_x.py::test_y"
X_Z = "tests/memory_of_you/test_x.py::test_z"
X_P1 = "tests/memory_of_you/test_x.py::test_p[1]"
X_P2 = "tests/memory_of_you/test_x.py::test_p[2]"
SETTINGS = "tests/memory_of_you/test_settings.py::test_default"
GRAPH_Y = "tests/memory_of_you/graph/test_x.py::test_y"


def _write(path: Path, text: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


@pytest.fixture
def project(pytester: pytest.Pytester) -> None:
    """A small project shaped like ours: the root conftest and mirrored test packages."""
    root = pytester.path
    _write(root / "conftest.py", ROOT_CONFTEST)
    _write(root / "tests" / "__init__.py")
    _write(root / "tests" / "memory_of_you" / "__init__.py")
    _write(root / "tests" / "memory_of_you" / "test_x.py", TEST_X)
    _write(root / "tests" / "memory_of_you" / "test_settings.py", TEST_SETTINGS)
    _write(root / "tests" / "memory_of_you" / "graph" / "__init__.py")
    _write(root / "tests" / "memory_of_you" / "graph" / "test_x.py", GRAPH_TEST_X)


# Child runs go through a subprocess. An in-process run shares this interpreter,
# where tests.memory_of_you is already imported from the real tree, and the
# project's same-named packages would resolve to those modules instead.
def _collected(result: pytest.RunResult) -> set[str]:
    assert result.ret == 0, result.outlines
    return {line for line in result.outlines if line.startswith("tests/")}


def test_a_module_key_selects_its_file_and_nothing_else(pytester, project):
    result = pytester.runpytest_subprocess(
        "--collect-only", "-q", "--filter", "memory_of_you.x"
    )

    assert _collected(result) == {X_Y, X_Z, X_P1, X_P2}


def test_a_package_key_selects_every_test_beneath_it(pytester, project):
    result = pytester.runpytest_subprocess(
        "--collect-only", "-q", "--filter", "memory_of_you.settings"
    )

    assert _collected(result) == {SETTINGS}


def test_a_test_key_is_its_node_id_in_dots(pytester, project):
    result = pytester.runpytest_subprocess(
        "--collect-only", "-q", "--filter", "memory_of_you.x.test_y"
    )

    assert _collected(result) == {X_Y}


def test_several_filters_are_or_ed(pytester, project):
    result = pytester.runpytest_subprocess(
        "--collect-only",
        "-q",
        "--filter",
        "memory_of_you.x.test_z",
        "--filter",
        "memory_of_you.settings",
    )

    assert _collected(result) == {X_Z, SETTINGS}


def test_a_filter_that_selects_nothing_exits_with_code_5(pytester, project):
    result = pytester.runpytest_subprocess("--filter", "memory_of_you.nosuch")

    assert result.ret == 5


def test_selected_tests_run_and_the_rest_are_deselected(pytester, project):
    result = pytester.runpytest_subprocess("--filter", "memory_of_you.settings")

    result.assert_outcomes(passed=1, deselected=5)


def test_without_a_filter_every_test_runs(pytester, project):
    result = pytester.runpytest_subprocess()

    result.assert_outcomes(passed=6)
