"""Tests for memory_of_you.mcp.cli: `moy-mcp` takes no arguments, refuses a bad setting in one line, and otherwise readies the process, builds the server and runs it on stdio, printing nothing."""

import re
import sys
import tomllib
from pathlib import Path

import pytest

from memory_of_you.mcp import cli
from memory_of_you.mcp.cli import main
from memory_of_you.mcp.settings import SERVER_URL_SENTENCE, TIMEOUT_SENTENCE

ROOT = Path(__file__).resolve().parents[3]
THE_ADDRESS = "http://127.0.0.1:8000"
TAKES_NO_ARGUMENTS = "moy-mcp: moy-mcp takes no arguments.\n"


@pytest.fixture(autouse=True)
def no_moy_variables(monkeypatch):
    for name in (
        "MOY_DATA_DIR",
        "MOY_OLLAMA_URL",
        "MOY_LOG_LEVEL",
        "MOY_MCP_SERVER_URL",
        "MOY_MCP_REQUEST_TIMEOUT_SECONDS",
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def nothing_started(monkeypatch):
    """The two steps after the settings: neither is reached when the command refuses to start."""

    def never(*args: object) -> None:
        raise AssertionError("the server was started")

    monkeypatch.setattr(cli, "prepare_process", never)
    monkeypatch.setattr(cli, "build_server", never)


@pytest.fixture
def readied(monkeypatch):
    """Stands in for `prepare_process`: records the call. Its logging and its guard stay with a process for good, so a test never runs it."""
    calls: list[object] = []
    monkeypatch.setattr(cli, "prepare_process", calls.append)
    return calls


@pytest.fixture
def steps(monkeypatch):
    """What `main` did, in order, with the serving cut short: the process readied, the server built, the server run."""
    done: list[tuple] = []
    monkeypatch.setattr(
        cli,
        "prepare_process",
        lambda settings: done.append(("readied", settings.data_dir)),
    )
    monkeypatch.setattr(
        cli,
        "build_server",
        lambda settings: done.append(("built", settings.server_url)) or "the server",
    )
    monkeypatch.setattr(cli, "_serve", lambda server: done.append(("run", server)))
    return done


# ---- An argument ----


@pytest.mark.parametrize("argv", [["--help"], ["serve"], ["-"], ["a", "b"]])
def test_an_argument_is_refused_in_one_line_and_nothing_is_started(
    argv, nothing_started, capsys
):
    assert main(argv) == 2

    assert capsys.readouterr() == ("", TAKES_NO_ARGUMENTS)


def test_with_no_argv_given_the_process_own_arguments_are_read(
    nothing_started, monkeypatch, capsys
):
    monkeypatch.setattr(sys, "argv", ["moy-mcp", "extra"])

    assert main() == 2

    assert capsys.readouterr() == ("", TAKES_NO_ARGUMENTS)


# ---- A bad setting ----


@pytest.mark.parametrize(
    ("name", "value", "sentence"),
    [
        pytest.param(
            "MOY_MCP_SERVER_URL",
            "https://127.0.0.1:8000",
            SERVER_URL_SENTENCE,
            id="https",
        ),
        pytest.param(
            "MOY_MCP_SERVER_URL",
            "http://example.com",
            SERVER_URL_SENTENCE,
            id="another-host",
        ),
        pytest.param(
            "MOY_MCP_SERVER_URL",
            "http://127.0.0.1:8000/elsewhere",
            SERVER_URL_SENTENCE,
            id="a-path",
        ),
        pytest.param(
            "MOY_MCP_REQUEST_TIMEOUT_SECONDS", "0", TIMEOUT_SENTENCE, id="zero"
        ),
        pytest.param(
            "MOY_MCP_REQUEST_TIMEOUT_SECONDS", "-5", TIMEOUT_SENTENCE, id="below-zero"
        ),
        pytest.param(
            "MOY_MCP_REQUEST_TIMEOUT_SECONDS",
            "abc",
            TIMEOUT_SENTENCE,
            id="not-a-number",
        ),
        pytest.param(
            "MOY_OLLAMA_URL",
            "ftp://127.0.0.1:1",
            "must start with http:// or https://",
            id="the-ollama-address",
        ),
        pytest.param(
            "MOY_LOG_LEVEL",
            "banana",
            "Input should be 'DEBUG', 'INFO', 'WARNING' or 'ERROR'",
            id="the-log-level",
        ),
    ],
)
def test_a_bad_setting_is_refused_in_the_one_line_of_its_sentence(
    name, value, sentence, nothing_started, monkeypatch, capsys
):
    monkeypatch.setenv(name, value)

    assert main([]) == 2

    out, err = capsys.readouterr()
    assert out == ""
    assert err == f"moy-mcp: {sentence}\n"
    assert value not in err


def test_two_bad_settings_give_the_first_line_only(
    nothing_started, monkeypatch, capsys
):
    monkeypatch.setenv("MOY_MCP_SERVER_URL", "https://127.0.0.1:8000")
    monkeypatch.setenv("MOY_MCP_REQUEST_TIMEOUT_SECONDS", "0")

    assert main([]) == 2

    assert capsys.readouterr().err == f"moy-mcp: {SERVER_URL_SENTENCE}\n"


# ---- A good start ----


def test_a_good_start_readies_the_process_then_builds_the_server_and_runs_it(
    tmp_path, monkeypatch, steps, capsys
):
    data_dir = tmp_path / "nowhere"
    monkeypatch.setenv("MOY_DATA_DIR", str(data_dir))
    monkeypatch.setenv("MOY_MCP_SERVER_URL", THE_ADDRESS)

    assert main([]) == 0

    assert steps == [
        ("readied", data_dir),
        ("built", THE_ADDRESS),
        ("run", "the server"),
    ]
    assert capsys.readouterr() == ("", "")


def test_nothing_is_printed_and_the_data_directory_is_neither_made_nor_looked_for(
    tmp_path, monkeypatch, readied, capsys
):
    """With the real `build_server`: a data directory that is not there and holds no token is no matter until a call comes."""
    data_dir = tmp_path / "nowhere"
    monkeypatch.setenv("MOY_DATA_DIR", str(data_dir))
    served = []
    monkeypatch.setattr(cli, "_serve", served.append)

    assert main([]) == 0

    assert len(served) == 1
    assert served[0].name == "memory-of-you"
    assert len(readied) == 1
    assert capsys.readouterr() == ("", "")
    assert list(tmp_path.iterdir()) == []


# ---- The entry points ----


def test_the_console_script_is_declared():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]

    assert project["scripts"]["moy-mcp"] == "memory_of_you.mcp.cli:main"


def test_just_mcp_runs_the_console_script():
    justfile = (ROOT / "justfile").read_text()

    assert re.search(r"^mcp:\n    uv run moy-mcp$", justfile, re.MULTILINE)
