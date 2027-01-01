"""Tests for `moy-open`: one request for a ticket with the token's header, one launch with the ticket in the fragment, and on any failure one line that holds neither."""

import tomllib
from collections.abc import Callable
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass
from io import StringIO
from pathlib import Path

import httpx
import pytest

from memory_of_you.api import open_page, tickets
from memory_of_you.api.open_page import main
from memory_of_you.api.token import TOKEN_FILE_NAME, ensure_token
from memory_of_you.settings import AppSettings

ROOT = Path(__file__).resolve().parents[3]
TICKET = "ticket-marker-7f3a-" + "x" * 24  # 43 characters, as a ticket the server makes
THE_SERVER = "http://127.0.0.1:8000"
A_TICKET = httpx.Response(200, json={"ticket": TICKET})
ENVELOPE = {
    "error": {
        "code": "UNAUTHORIZED",
        "message": "The request carries no valid caller token.",
    }
}


class Server(httpx.BaseTransport):
    """The server in place of the real one: each request it took, and what it answers, a response or an error to raise."""

    def __init__(
        self, answer: httpx.Response | Callable[[httpx.Request], Exception]
    ) -> None:
        self.answer = answer
        self.requests: list[httpx.Request] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if callable(self.answer):
            raise self.answer(request)
        return self.answer


class Browser:
    """The browser in place of the real one: each address it was given, and what it answers or raises."""

    def __init__(self, answer: bool | Exception = True) -> None:
        self.answer = answer
        self.addresses: list[str] = []

    def __call__(self, address: str) -> bool:
        self.addresses.append(address)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@dataclass
class Run:
    """One run of the command: its exit status, and what it wrote to stdout and to stderr."""

    status: int
    out: str
    err: str


class MoyOpen:
    """`moy-open` as a test runs it: a data directory of its own, a recorded prepare_process, and the server and the browser in place of the real ones."""

    def __init__(self, monkeypatch, tmp_path: Path) -> None:
        self.data_dir = tmp_path / "data"
        monkeypatch.setenv("MOY_DATA_DIR", str(self.data_dir))
        self.prepared: list[AppSettings] = []
        monkeypatch.setattr(open_page, "prepare_process", self.prepare)
        self.server = Server(A_TICKET)
        self.browser = Browser()

    def prepare(self, settings: AppSettings) -> None:
        """Stands in for `prepare_process`: records the call; its logging and its guard stay with a process for good."""
        self.prepared.append(settings)

    def given_a_token(self) -> str:
        """Make the token file as a start of the server does; the token it holds."""
        self.data_dir.mkdir()
        return ensure_token(self.data_dir)

    def run(self, *arguments: str) -> Run:
        """Run the command on `arguments`, against this test's server and browser."""
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            status = main(list(arguments), transport=self.server, launch=self.browser)
        return Run(status, out.getvalue(), err.getvalue())


@pytest.fixture
def command(monkeypatch, tmp_path) -> MoyOpen:
    return MoyOpen(monkeypatch, tmp_path)


def under(data_dir: Path) -> list[str]:
    """The names under `data_dir`."""
    return sorted(path.name for path in data_dir.iterdir())


def its_one_line(run: Run) -> str:
    """The one line a failed run wrote on stderr, after checking it is all that run wrote."""
    assert run.status == 1
    assert run.out == ""
    (line,) = run.err.splitlines()
    assert run.err.endswith("\n")
    return line


def holds_nothing_secret(run: Run, *secrets: str) -> None:
    """Check that nothing `run` wrote holds any of `secrets`."""
    written = run.out + run.err
    assert all(secret not in written for secret in secrets)


# ---- The first test of the area ----


def test_on_success_one_request_with_the_header_one_launch_with_the_ticket_and_nothing_written(
    command,
):
    token = command.given_a_token()

    run = command.run()

    assert (run.status, run.out, run.err) == (0, "", "")
    (request,) = command.server.requests
    assert request.method == "POST"
    assert str(request.url) == f"{THE_SERVER}/api/tickets"
    assert request.headers["authorization"] == f"Bearer {token}"
    (address,) = command.browser.addresses
    assert address == f"{THE_SERVER}/#ticket={TICKET}"  # and nothing of the token
    assert token not in address
    (settings,) = command.prepared
    assert settings.data_dir == command.data_dir


# ---- The four failures ----


def test_with_no_token_file_it_fails_in_one_line_and_leaves_the_directory_as_it_was(
    command,
):
    command.data_dir.mkdir()
    assert under(command.data_dir) == []

    line = its_one_line(command.run())

    assert line.startswith("moy-open: ")
    assert str(command.data_dir / TOKEN_FILE_NAME) in line
    assert under(command.data_dir) == []  # the file is never made here
    assert command.server.requests == []
    assert command.browser.addresses == []


def test_a_token_file_that_holds_no_token_fails_in_one_line_that_does_not_say_what_it_holds(
    command,
):
    command.data_dir.mkdir()
    (command.data_dir / TOKEN_FILE_NAME).write_text("marker-7f3a with a space")

    run = command.run()

    assert "marker-7f3a" not in its_one_line(run)
    assert command.browser.addresses == []


NOT_REACHABLE = [
    (
        "refused",
        "ConnectError",
        lambda request: httpx.ConnectError("refused", request=request),
    ),
    (
        "no answer in time",
        "ReadTimeout",
        lambda request: httpx.ReadTimeout("timed out", request=request),
    ),
]


@pytest.mark.parametrize(
    "failure", [row[2] for row in NOT_REACHABLE], ids=[row[0] for row in NOT_REACHABLE]
)
def test_a_server_that_does_not_answer_fails_in_one_line_naming_the_address(
    command, failure
):
    token = command.given_a_token()
    command.server = Server(failure)

    run = command.run()

    line = its_one_line(run)
    assert line.startswith(f"moy-open: The server did not answer at {THE_SERVER} (")
    assert type(failure(None)).__name__ in line  # what went wrong, by its name alone
    assert command.browser.addresses == []
    holds_nothing_secret(run, token, TICKET)


NO_TICKET = [
    ("a 401", httpx.Response(401, json=ENVELOPE)),
    ("a 404", httpx.Response(404, json=ENVELOPE)),
    ("a 500", httpx.Response(500, text="the other app's error page")),
    ("no body", httpx.Response(200)),
    ("a body that is not JSON", httpx.Response(200, text="<html>a page</html>")),
    ("JSON without a ticket", httpx.Response(200, json={"token": "x" * 43})),
    ("an empty ticket", httpx.Response(200, json={"ticket": ""})),
    (
        "a ticket a command line could read otherwise",
        httpx.Response(200, json={"ticket": "x y; rm -rf /"}),
    ),
    (
        "a body longer than any answer about a ticket",
        httpx.Response(200, json={"ticket": "x" * 5000}),
    ),
]


@pytest.mark.parametrize(
    "answer", [row[1] for row in NO_TICKET], ids=[row[0] for row in NO_TICKET]
)
def test_an_answer_that_is_no_ticket_fails_in_one_line_that_quotes_nothing_of_it(
    command, answer
):
    token = command.given_a_token()
    command.server = Server(answer)

    run = command.run()

    line = its_one_line(run)
    assert line.startswith(f"moy-open: The server at {THE_SERVER} answered")
    assert not answer.text or answer.text not in line  # nothing of it is echoed
    assert "rm -rf" not in line
    assert command.browser.addresses == []
    holds_nothing_secret(run, token, TICKET)


def test_a_401_says_the_server_holds_another_token_and_to_start_it_again(command):
    command.given_a_token()
    command.server = Server(httpx.Response(401, json=ENVELOPE))

    line = its_one_line(command.run())

    assert "401" in line
    assert "again" in line


def test_a_redirect_is_answered_and_not_followed(command):
    command.given_a_token()
    command.server = Server(httpx.Response(302, headers={"location": "/elsewhere"}))

    line = its_one_line(command.run())

    assert "302" in line
    assert len(command.server.requests) == 1  # the one it made, and no second
    assert command.browser.addresses == []


@pytest.mark.parametrize(
    "answer", [False, OSError("no xdg-open")], ids=["it answered False", "it raised"]
)
def test_when_no_browser_starts_it_fails_in_one_line_without_the_ticket(
    command, answer
):
    token = command.given_a_token()
    command.browser = Browser(answer)

    run = command.run()

    line = its_one_line(run)
    assert line.startswith("moy-open: No browser")
    assert command.browser.addresses == [
        f"{THE_SERVER}/#ticket={TICKET}"
    ]  # it was asked
    holds_nothing_secret(run, token, TICKET)


# ---- Over every outcome ----


def refused_connection(request: httpx.Request) -> Exception:
    return httpx.ConnectError("refused", request=request)


def with_a_token(command: MoyOpen) -> str:
    return command.given_a_token()


def without_a_token_file(command: MoyOpen) -> str:
    command.data_dir.mkdir()
    return ""


def with_the_server_unreachable(command: MoyOpen) -> str:
    token = command.given_a_token()
    command.server = Server(refused_connection)
    return token


def with_no_ticket_in_the_answer(command: MoyOpen) -> str:
    token = command.given_a_token()
    command.server = Server(httpx.Response(200, json={"ticket": ""}))
    return token


def with_no_browser_starting(command: MoyOpen) -> str:
    token = command.given_a_token()
    command.browser = Browser(False)
    return token


OUTCOMES = [
    ("opened", with_a_token),
    ("no token file", without_a_token_file),
    ("the server not reachable", with_the_server_unreachable),
    ("no ticket in the answer", with_no_ticket_in_the_answer),
    ("no browser started", with_no_browser_starting),
]


@pytest.mark.parametrize(
    "arrange", [row[1] for row in OUTCOMES], ids=[row[0] for row in OUTCOMES]
)
def test_over_each_outcome_no_line_holds_the_token_or_a_ticket(command, arrange):
    token = arrange(command)
    secrets = [TICKET, token] if token else [TICKET]

    run = command.run()

    holds_nothing_secret(run, *secrets)
    # Every outcome but the first is a failure, which is one line and exit 1.
    assert (run.status, run.err.count("\n")) == (
        (0, 0) if arrange is with_a_token else (1, 1)
    )


# ---- The arguments ----


@pytest.mark.parametrize(
    "host, port, address",
    [
        ("localhost", "8123", "http://localhost:8123"),
        ("::1", "8000", "http://[::1]:8000"),
    ],
    ids=["another host and port", "an IPv6 literal"],
)
def test_the_host_and_the_port_reach_the_request_and_the_address(
    command, host, port, address
):
    command.given_a_token()

    assert command.run("--host", host, "--port", port).status == 0

    (request,) = command.server.requests
    assert str(request.url) == f"{address}/api/tickets"
    assert command.browser.addresses == [f"{address}/#ticket={TICKET}"]


def test_a_setting_the_environment_refused_fails_in_one_line_naming_it_and_not_its_value(
    command, monkeypatch
):
    monkeypatch.setenv("MOY_LOG_LEVEL", "LOUD-marker")

    line = its_one_line(command.run())

    assert "MOY_LOG_LEVEL" in line
    assert "LOUD-marker" not in line
    assert command.browser.addresses == []


# ---- The client ----


def test_the_client_ignores_the_environment_follows_no_redirect_and_waits_five_seconds():
    client = open_page.build_client()
    try:
        assert client.trust_env is False
        assert client.follow_redirects is False
        assert client.timeout == httpx.Timeout(5.0)
    finally:
        client.close()


def test_the_command_asks_through_that_client(monkeypatch, command):
    command.given_a_token()
    built: list[httpx.Client] = []
    real = open_page.build_client
    monkeypatch.setattr(
        open_page,
        "build_client",
        lambda transport=None: built.append(real(transport)) or built[-1],
    )

    assert command.run().status == 0

    (client,) = built
    assert client.is_closed  # used once, and shut


# ---- How it is declared ----


def test_moy_open_is_declared_as_a_console_script():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]

    assert project["scripts"]["moy-open"] == "memory_of_you.api.open_page:main"


def recipe_of(name: str) -> list[str]:
    """The lines of the justfile's recipe `name`, from its head to the line before the next recipe or comment."""
    lines = (ROOT / "justfile").read_text().splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(f"{name} "))
    end = start + 1
    while end < len(lines) and (lines[end].startswith(" ") or not lines[end]):
        end += 1
    return [line for line in lines[start:end] if line]


def test_just_open_runs_moy_open_with_the_host_and_the_port_as_just_serve_takes_them():
    assert recipe_of("open") == [
        "open host='127.0.0.1' port='8000':",
        "    uv run moy-open --host {{host}} --port {{port}}",
    ]
    assert recipe_of("serve")[0] == "serve host='127.0.0.1' port='8000':"


# ---- `--link`: the line for another device ----

A_DEVICE = "192.168.1.20"
THE_LINE = (
    "Open on your device within 60 seconds, with the server started as "
    f"just serve 0.0.0.0: http://{A_DEVICE}:8000/#ticket={TICKET}"
)
THE_HOSTS_LINE = (
    "moy-open: asks for a ticket on this machine only; '{host}' is not loopback, "
    "so nothing was sent."
)
THE_ADDRESSES_LINE = (
    "moy-open: just link takes this machine's IPv4 or IPv6 address; '{address}' "
    "is not one, so nothing was asked."
)


@pytest.fixture
def reads(monkeypatch) -> list:
    """Each call of `read_token` the command made, in place of reading the file."""
    calls: list[Path] = []
    monkeypatch.setattr(
        open_page, "read_token", lambda data_dir: calls.append(data_dir)
    )
    return calls


def refused_before_the_process_and_the_token_file(command, reads) -> None:
    """What a refusal before `prepare_process` leaves: no process readied, no token file read, no request, no launch."""
    assert command.prepared == []  # before prepare_process
    assert reads == []  # the token file not read
    assert command.server.requests == []
    assert command.browser.addresses == []


def test_with_link_one_request_with_the_header_the_line_on_stdout_no_launch_and_nothing_else(
    command,
):
    token = command.given_a_token()

    run = command.run("--link", A_DEVICE)

    assert (run.status, run.out, run.err) == (0, THE_LINE + "\n", "")
    (request,) = command.server.requests
    assert request.method == "POST"
    assert str(request.url) == f"{THE_SERVER}/api/tickets"  # asked on this machine
    assert request.headers["authorization"] == f"Bearer {token}"
    assert command.browser.addresses == []  # no browser is opened
    (settings,) = command.prepared
    assert settings.data_dir == command.data_dir
    holds_nothing_secret(run, token)  # the line holds a ticket, never the token


@pytest.mark.parametrize(
    "address, port, printed",
    [
        ("fd00::1", "8000", "http://[fd00::1]:8000"),
        (A_DEVICE, "8123", f"http://{A_DEVICE}:8123"),
    ],
    ids=["an IPv6 address, in brackets", "another port"],
)
def test_the_line_holds_the_address_given_and_the_port_of_the_request(
    command, address, port, printed
):
    command.given_a_token()

    run = command.run("--link", address, "--port", port)

    assert run.out == THE_LINE.replace(f"http://{A_DEVICE}:8000", printed) + "\n"
    (request,) = command.server.requests
    assert str(request.url) == f"http://127.0.0.1:{port}/api/tickets"


def test_the_seconds_in_the_line_are_read_from_the_store_when_the_command_runs(
    command, monkeypatch
):
    command.given_a_token()
    monkeypatch.setattr(tickets, "TICKET_TTL_SECONDS", 300)

    run = command.run("--link", A_DEVICE)

    assert run.out == THE_LINE.replace("within 60 seconds", "within 300 seconds") + "\n"


def test_with_link_the_ticket_is_still_asked_where_the_host_says(command):
    command.given_a_token()

    run = command.run("--link", A_DEVICE, "--host", "localhost", "--port", "8123")

    assert run.status == 0
    (request,) = command.server.requests
    assert str(request.url) == "http://localhost:8123/api/tickets"
    assert (
        run.out
        == THE_LINE.replace(f"http://{A_DEVICE}:8000", f"http://{A_DEVICE}:8123") + "\n"
    )


@pytest.mark.parametrize(
    "answer", [False, OSError("no xdg-open")], ids=["it answered False", "it raised"]
)
def test_with_link_launches_nothing_whatever_the_browser_would_have_answered(
    command, answer
):
    command.given_a_token()
    command.browser = Browser(answer)

    run = command.run("--link", A_DEVICE)

    assert (run.status, run.out) == (0, THE_LINE + "\n")
    assert command.browser.addresses == []


# ---- A host that is not loopback ----


NOT_LOOPBACK = [
    ("an address of a network", "192.168.1.5"),
    ("the wildcard", "0.0.0.0"),
    ("the IPv6 wildcard", "::"),
    ("a name of the network", "moy.local"),
    ("an address of a network, mapped in IPv6", "::ffff:192.168.1.5"),
    ("a name that mimics the loopback name", "localhost.evil.example"),
    ("a line break after the loopback name, in upper case", "LOCALHOST\nrm -rf /"),
]


@pytest.mark.parametrize(
    "host", [row[1] for row in NOT_LOOPBACK], ids=[row[0] for row in NOT_LOOPBACK]
)
@pytest.mark.parametrize(
    "link", [(), ("--link", A_DEVICE)], ids=["without --link", "with --link"]
)
def test_a_host_that_is_not_loopback_is_refused_in_one_line_before_the_token_file_is_read(
    command, reads, host, link
):
    line = its_one_line(command.run("--host", host, *link))

    assert line == THE_HOSTS_LINE.format(host=" ".join(host.splitlines()))
    refused_before_the_process_and_the_token_file(command, reads)


LOOPBACK = [
    ("the loopback address", "127.0.0.1", "http://127.0.0.1:8000"),
    ("LOCALHOST, in upper case", "LOCALHOST", "http://localhost:8000"),
    ("another loopback address", "127.5.6.7", "http://127.5.6.7:8000"),
    ("an address mapped in IPv6", "::ffff:127.0.0.1", "http://[::ffff:127.0.0.1]:8000"),
]


@pytest.mark.parametrize(
    "host, address", [row[1:] for row in LOOPBACK], ids=[row[0] for row in LOOPBACK]
)
def test_a_loopback_host_goes_through_in_any_case_and_as_mapped(command, host, address):
    command.given_a_token()

    assert command.run("--host", host).status == 0

    (request,) = command.server.requests
    assert str(request.url) == f"{address}/api/tickets"
    assert len(command.browser.addresses) == 1  # and the page was opened


# ---- An address that is no literal, or names no machine ----


NOT_AN_ADDRESS = [
    ("a name", "moy.local"),
    ("the loopback name", "localhost"),
    ("an address as a URL", "http://192.168.1.20"),
    ("the wildcard", "0.0.0.0"),
    ("the IPv6 wildcard", "::"),
    ("an address with leading zeros", "192.168.001.020"),
    ("an address and a port", "192.168.1.20:8000"),
    ("a name that mimics an address", "192.168.1.20.evil.com"),
    ("nothing", ""),
    ("a line break in the address", "192.168.1.20\nrm -rf /"),
]


@pytest.mark.parametrize(
    "address",
    [row[1] for row in NOT_AN_ADDRESS],
    ids=[row[0] for row in NOT_AN_ADDRESS],
)
def test_an_address_that_is_no_literal_or_names_no_machine_is_refused_in_one_line_before_the_token_file_is_read(
    command, reads, address
):
    line = its_one_line(command.run("--link", address))

    assert line == THE_ADDRESSES_LINE.format(address=" ".join(address.splitlines()))
    refused_before_the_process_and_the_token_file(command, reads)


# ---- The failures of `just link`, worded as `just open` words them ----


def test_with_link_and_no_token_file_it_fails_in_one_line_and_leaves_the_directory_as_it_was(
    command,
):
    command.data_dir.mkdir()
    assert under(command.data_dir) == []

    line = its_one_line(command.run("--link", A_DEVICE))

    assert line.startswith("moy-open: ")
    assert str(command.data_dir / TOKEN_FILE_NAME) in line
    assert under(command.data_dir) == []  # the file is never made here
    assert command.server.requests == []
    assert command.browser.addresses == []


def test_with_link_a_token_file_that_holds_no_token_fails_in_one_line_that_says_nothing_of_it(
    command,
):
    command.data_dir.mkdir()
    (command.data_dir / TOKEN_FILE_NAME).write_text("marker-7f3a with a space")

    line = its_one_line(command.run("--link", A_DEVICE))

    assert "marker-7f3a" not in line
    assert command.server.requests == []


def test_with_link_a_setting_the_environment_refused_is_said_first(
    command, monkeypatch
):
    monkeypatch.setenv("MOY_LOG_LEVEL", "LOUD-marker")

    line = its_one_line(command.run("--link", "moy.local", "--host", "192.168.1.5"))

    assert "MOY_LOG_LEVEL" in line
    assert "LOUD-marker" not in line
    assert "moy.local" not in line and "192.168.1.5" not in line
    assert command.prepared == []


def test_the_hosts_refusal_comes_before_the_addresses(command, reads):
    line = its_one_line(command.run("--link", "moy.local", "--host", "192.168.1.5"))

    assert line == THE_HOSTS_LINE.format(host="192.168.1.5")
    refused_before_the_process_and_the_token_file(command, reads)


@pytest.mark.parametrize(
    "failure", [row[2] for row in NOT_REACHABLE], ids=[row[0] for row in NOT_REACHABLE]
)
def test_with_link_a_server_that_does_not_answer_fails_in_one_line_naming_the_address(
    command, failure
):
    token = command.given_a_token()
    command.server = Server(failure)

    run = command.run("--link", A_DEVICE)

    line = its_one_line(run)
    assert line.startswith(f"moy-open: The server did not answer at {THE_SERVER} (")
    assert command.browser.addresses == []
    holds_nothing_secret(run, token, TICKET)


@pytest.mark.parametrize(
    "answer", [row[1] for row in NO_TICKET], ids=[row[0] for row in NO_TICKET]
)
def test_with_link_an_answer_that_is_no_ticket_fails_in_one_line_that_quotes_nothing_of_it(
    command, answer
):
    token = command.given_a_token()
    command.server = Server(answer)

    run = command.run("--link", A_DEVICE)

    line = its_one_line(run)
    assert line.startswith(f"moy-open: The server at {THE_SERVER} answered")
    assert not answer.text or answer.text not in line  # nothing of it is echoed
    assert "rm -rf" not in line
    assert command.browser.addresses == []
    holds_nothing_secret(run, token, TICKET)


def test_with_link_a_401_says_the_server_holds_another_token_and_to_start_it_again(
    command,
):
    command.given_a_token()
    command.server = Server(httpx.Response(401, json=ENVELOPE))

    line = its_one_line(command.run("--link", A_DEVICE))

    assert "401" in line
    assert "again" in line


def test_with_link_a_redirect_is_answered_and_not_followed(command):
    command.given_a_token()
    command.server = Server(httpx.Response(302, headers={"location": "/elsewhere"}))

    line = its_one_line(command.run("--link", A_DEVICE))

    assert "302" in line
    assert len(command.server.requests) == 1  # the one it made, and no second
    assert command.browser.addresses == []


# ---- Over every outcome with `--link` ----


def with_a_token_file_holding_no_token(command: MoyOpen) -> str:
    command.data_dir.mkdir()
    marker = "marker-7f3a with a space"
    (command.data_dir / TOKEN_FILE_NAME).write_text(marker)
    return marker


def with_a_redirect(command: MoyOpen) -> str:
    token = command.given_a_token()
    command.server = Server(httpx.Response(302, headers={"location": "/elsewhere"}))
    return token


LINK_OUTCOMES = [
    ("printed", with_a_token),
    ("no token file", without_a_token_file),
    ("a token file that holds no token", with_a_token_file_holding_no_token),
    ("the server not reachable", with_the_server_unreachable),
    ("no ticket in the answer", with_no_ticket_in_the_answer),
    ("a redirect", with_a_redirect),
]


@pytest.mark.parametrize(
    "arrange", [row[1] for row in LINK_OUTCOMES], ids=[row[0] for row in LINK_OUTCOMES]
)
def test_over_each_outcome_with_link_no_line_holds_the_token_and_nothing_is_launched(
    command, arrange
):
    secret = arrange(command)

    run = command.run("--link", A_DEVICE)

    # The line of a success holds the ticket by design, and the token never.
    holds_nothing_secret(run, *([secret] if secret else []))
    assert (TICKET in run.out) is (arrange is with_a_token)
    assert (run.status, run.err.count("\n")) == (
        (0, 0) if arrange is with_a_token else (1, 1)
    )
    assert command.browser.addresses == []
