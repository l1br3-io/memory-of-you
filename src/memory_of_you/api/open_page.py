"""`moy-open`: asks the running server for a ticket and opens the page with it, or with `--link` prints a one-time address for another device. It reads the token file and never makes it, prints the token whatever happens nowhere, and prints a ticket in the one line of `--link` alone."""

import argparse
import ipaddress
import json
import re
import sys
import webbrowser
from collections.abc import Callable, Sequence

import httpx
from pydantic import ValidationError

from memory_of_you.api import tickets
from memory_of_you.api.middleware import is_address
from memory_of_you.api.settings import ANY_ADDRESS
from memory_of_you.api.token import read_token
from memory_of_you.errors import MoyError
from memory_of_you.guard import LOOPBACK_NAME, prepare_process
from memory_of_you.settings import AppSettings

OPENED = 0
FAILED = 1
TIMEOUT_SECONDS = 5.0
TICKETS_PATH = "/api/tickets"
FRAGMENT = "#ticket="
# An answer about a ticket is under a hundred bytes. More than this is not
# one, and is not read further.
LONGEST_ANSWER = 4096
# What the page will trade, and what may stand in an address handed to another
# process: letters, digits, a dash or an underscore, and nothing else.
A_TICKET = re.compile(r"[A-Za-z0-9_-]{1,256}")

START_THE_SERVER = "Start it with: just serve"
NOT_OUR_SERVER = f"Is the memory-of-you server running there? {START_THE_SERVER}"
START_THE_BROWSER = "Point the BROWSER variable at a browser and run just open again"


def build_client(transport: httpx.BaseTransport | None = None) -> httpx.Client:
    """The one client `moy-open` talks to the server with: no proxy out of the environment, no redirect followed, and five seconds to wait."""
    return httpx.Client(
        trust_env=False,
        follow_redirects=False,
        timeout=TIMEOUT_SECONDS,
        transport=transport,
    )


def main(
    argv: Sequence[str] | None = None,
    *,
    transport: httpx.BaseTransport | None = None,
    launch: Callable[[str], bool] = webbrowser.open,
) -> int:
    """Run `moy-open` from the command line and return its exit code: with `--link`, 0 and one line on stdout; without it, 0 and nothing printed when a browser's launcher started; 1 and one line on stderr otherwise."""
    arguments = _parse(argv)
    try:
        settings = AppSettings()
    except ValidationError as error:
        return _refuse(
            "A setting has a value it cannot take", f"Check {_refused(error)}"
        )
    # Both stand before prepare_process, so a run refused here leaves the
    # process as it was. The host comes first: its check holds for a run
    # without --link as well.
    if not _is_loopback(arguments.host.lower()):
        return _refuse(
            f"asks for a ticket on this machine only; '{arguments.host}' is not loopback,",
            "so nothing was sent.",
        )
    if arguments.link is not None and not _names_a_machine(arguments.link):
        return _refuse(
            f"just link takes this machine's IPv4 or IPv6 address; '{arguments.link}' is not one,",
            "so nothing was asked.",
        )
    try:
        if arguments.link is None:
            _open(
                _address(arguments.host, arguments.port),
                settings,
                transport=transport,
                launch=launch,
            )
        else:
            _link(
                arguments.link,
                arguments.host,
                arguments.port,
                settings,
                transport=transport,
            )
    except MoyError as error:
        return _refuse(error.message, error.hint)
    return OPENED


def _is_loopback(host: str) -> bool:
    """Whether `host` is the loopback name, or an address whose `is_loopback` is true once an IPv4-mapped one is read as its IPv4; `host` comes in lower case.

    Not `guard.host_is_allowed`, which also lets the Ollama host through:
    a ticket is asked for on this machine alone.
    """
    if host == LOOPBACK_NAME:
        return True
    try:
        address = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return False
    if address.version == 6 and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return address.is_loopback


def _names_a_machine(address: str) -> bool:
    """Whether `address` is an address literal that names a machine: `is_address` reads it, and it is not the unspecified address, which names none."""
    return is_address(address) and not ipaddress.ip_address(address).is_unspecified


def _link(
    address: str,
    host: str,
    port: int,
    settings: AppSettings,
    *,
    transport: httpx.BaseTransport | None,
) -> None:
    """What `--link` does, in order: ready the process, read the token, ask the server on this machine for a ticket, print the one-time address for the device; a failure is a `MoyError`. No browser is opened."""
    prepare_process(settings)
    ticket = _ticket_from(
        _address(host, port), read_token(settings.data_dir), transport
    )
    print(
        "Open on your device within "
        f"{tickets.TICKET_TTL_SECONDS} seconds, with the server started as "
        f"just serve {ANY_ADDRESS}: {_address(address, port)}/{FRAGMENT}{ticket}"
    )


def _open(
    server: str,
    settings: AppSettings,
    *,
    transport: httpx.BaseTransport | None,
    launch: Callable[[str], bool],
) -> None:
    """What one run does, in order: ready the process, read the token, ask the server for a ticket, open the page with it; a failure is a `MoyError`."""
    prepare_process(settings)
    ticket = _ticket_from(server, read_token(settings.data_dir), transport)
    try:
        started = launch(f"{server}/{FRAGMENT}{ticket}")
    except OSError as error:
        started, why = False, f" ({type(error).__name__})"
    else:
        why = ""
    if not started:
        raise MoyError(
            "BROWSER_NOT_STARTED",
            "No browser could be started" + why,
            START_THE_BROWSER,
        )


def _ticket_from(server: str, token: str, transport: httpx.BaseTransport | None) -> str:
    """The ticket the server at `server` gives a caller holding `token`; a `MoyError` when it does not answer, or answers anything but a ticket.

    The answer is a stranger's until it is a ticket: nothing of it is kept
    but the ticket, nothing of it is said, and no more than a ticket's answer
    is read.
    """
    try:
        with (
            build_client(transport) as client,
            client.stream(
                "POST", f"{server}{TICKETS_PATH}", headers=_bearer(token)
            ) as answered,
        ):
            if answered.status_code != 200:
                raise _no_ticket(
                    server,
                    f"answered {answered.status_code}, and no ticket",
                    _hint_for(answered.status_code),
                )
            body = bytearray()
            for chunk in answered.iter_bytes():
                body += chunk
                if len(body) > LONGEST_ANSWER:
                    raise _no_ticket(
                        server, "answered more than a ticket's answer", NOT_OUR_SERVER
                    )
    except httpx.HTTPError as error:
        raise MoyError(
            "SERVER_UNREACHABLE",
            f"The server did not answer at {server} ({type(error).__name__}).",
            START_THE_SERVER,
        ) from None
    try:
        held = json.loads(body)
    except (ValueError, RecursionError):
        held = None
    ticket = held.get("ticket") if isinstance(held, dict) else None
    if not isinstance(ticket, str) or not A_TICKET.fullmatch(ticket):
        raise _no_ticket(server, "answered no ticket", NOT_OUR_SERVER)
    return ticket


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _no_ticket(server: str, what: str, hint: str) -> MoyError:
    return MoyError(
        "SERVER_ANSWERED_NO_TICKET", f"The server at {server} {what}.", hint
    )


def _hint_for(status: int) -> str:
    if status == 401:
        # The server read the token file when it started, and the file says
        # something else now.
        return "The server holds another token than the file does, from an earlier start: start it again with just serve"
    return NOT_OUR_SERVER


def _address(host: str, port: int) -> str:
    """The server's address as one URL: an IPv6 literal in its brackets."""
    return f"http://[{host}]:{port}" if ":" in host else f"http://{host}:{port}"


def _refuse(message: str, hint: str) -> int:
    """Say on stderr, in one line, why nothing was opened or printed, and return the exit code of a failure."""
    # One line whatever a path or an argument holds: a line break in either ends here.
    print(" ".join(f"moy-open: {message} {hint}".splitlines()), file=sys.stderr)
    return FAILED


def _refused(error: ValidationError) -> str:
    """The environment variables whose values the settings refused, by name: the values themselves are never printed."""
    prefix = AppSettings.model_config["env_prefix"]
    return ", ".join(
        f"{prefix}{'.'.join(str(part) for part in failed['loc']).upper()}"
        for failed in error.errors()
    )


def _parse(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """The command's arguments: the server's host and port, as `just serve` takes them and with the same defaults; and `--link`, which prints an address for another device instead of opening a browser."""
    parser = argparse.ArgumentParser(
        prog="moy-open",
        description="Open the Memory of You page in the default browser, through a ticket from the running server; or, with --link, print a one-time address for another device.",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="where the server listens, on this machine (default: 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="the port the server listens on (default: 8000)",
    )
    parser.add_argument(
        "--link",
        metavar="ADDRESS",
        default=None,
        help="print a one-time address for another device, at this machine's IPv4 or IPv6 address, and open no browser",
    )
    return parser.parse_args(argv)
