"""The --filter option `just test` assumes: select tests by a dotted key derived from the node id."""

from collections.abc import Sequence

import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--filter",
        action="append",
        default=None,
        metavar="DOTTED",
        help="run only tests whose key equals this or continues with it and a dot (repeatable)",
    )


def _key(nodeid: str) -> str:
    """Return the key of a node id: tests/memory_of_you/test_x.py::test_y is memory_of_you.x.test_y."""
    path, _, in_file = nodeid.partition("::")
    *dirs, name = path.split("/")
    name = name.removesuffix(".py").removeprefix("test_")
    return ".".join([*dirs[1:], name, *in_file.split("::")])


def _selected(key: str, filters: Sequence[str]) -> bool:
    return any(key == given or key.startswith(given + ".") for given in filters)


def pytest_collection_modifyitems(
    config: pytest.Config, items: list[pytest.Item]
) -> None:
    filters = config.getoption("--filter")
    if not filters:
        return
    kept, dropped = [], []
    for item in items:
        (kept if _selected(_key(item.nodeid), filters) else dropped).append(item)
    config.hook.pytest_deselected(items=dropped)
    items[:] = kept
