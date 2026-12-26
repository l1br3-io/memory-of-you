"""Tests for the tickets: asked for with the token, traded once for it, and worth nothing after a minute, a use or a restart."""

import hashlib
import json
import re
import time
from pathlib import Path

import httpx
import pytest

from memory_of_you.api.tickets import TICKET_TTL_SECONDS, TicketStore
from memory_of_you.api.token import read_token
from tests.memory_of_you.api.conftest import JSON, Api, Clock, envelope
from tests.memory_of_you.api.test_caller import bearer
from tests.memory_of_you.api.test_middleware import TOO_LARGE, carrying

INVALID_TICKET = {
    "error": {"code": "INVALID_TICKET", "message": "The ticket is not valid."}
}
TICKET_ALPHABET = re.compile(r"[A-Za-z0-9_-]{43}")  # what token_urlsafe(32) writes


def asked(api: Api, client: httpx.Client) -> str:
    """A ticket from the server, asked for by a caller that holds the token."""
    return client.post("/api/tickets", headers=bearer(api)).json()["ticket"]


def trade(client: httpx.Client, ticket: str) -> httpx.Response:
    """A caller's try at trading `ticket`, carrying no token: the one route that needs none."""
    return client.post("/api/token", json={"ticket": ticket})


def store_of(client: httpx.Client) -> TicketStore:
    """The ticket store of the app behind `client`."""
    return client.app.state.tickets


def under(data_dir: Path) -> list[str]:
    """Everything under `data_dir`, by its path relative to it."""
    return sorted(str(path.relative_to(data_dir)) for path in data_dir.rglob("*"))


@pytest.fixture
def a_caller(api):
    """The api under test and a client of it that carries no token; a test adds the header where it is asked for."""
    with api.serving(without_token=True) as client:
        yield api, client


# ---- The first test of the area ----


def test_a_ticket_nobody_issued_is_401_invalid_ticket_with_no_token_in_the_body(api):
    with api.serving(without_token=True) as client:
        response = trade(client, "x" * 43)

    assert response.status_code == 401
    assert response.json() == INVALID_TICKET
    assert read_token(api.data_dir) not in response.text
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["www-authenticate"] == "Bearer"
    carrying(response, 401)


# ---- Asking for a ticket ----


def test_tickets_asked_without_the_token_is_401_and_no_ticket_exists_to_be_traded(api):
    with api.serving(without_token=True) as client:
        response = client.post("/api/tickets")

        assert response.status_code == 401
        assert envelope(response)["code"] == "UNAUTHORIZED"
        assert len(store_of(client)) == 0
        assert trade(client, "x" * 43).json() == INVALID_TICKET


def test_tickets_asked_with_the_token_and_no_body_answers_one_ticket_of_43_characters(
    a_caller,
):
    api, client = a_caller
    response = client.post("/api/tickets", headers=bearer(api))

    assert response.status_code == 200
    assert set(response.json()) == {"ticket"}
    ticket = response.json()["ticket"]
    assert TICKET_ALPHABET.fullmatch(ticket)  # 43 characters, each safe in a fragment
    assert response.headers["cache-control"] == "no-store"
    assert read_token(api.data_dir) not in response.text  # a ticket, never the token


# ---- Traded once ----


def test_a_ticket_is_traded_once_for_the_caller_token_by_a_caller_without_the_token(
    a_caller,
):
    api, client = a_caller
    ticket = asked(api, client)

    first = trade(client, ticket)
    second = trade(client, ticket)

    assert first.status_code == 200
    assert first.json() == {"token": read_token(api.data_dir)}
    assert first.headers["cache-control"] == "no-store"
    assert second.status_code == 401
    assert second.json() == INVALID_TICKET


def test_a_ticket_still_in_time_survives_a_trade_that_never_reached_it(a_caller):
    api, client = a_caller
    ticket = asked(api, client)

    not_json = client.post(
        "/api/token",
        content=json.dumps({"ticket": ticket}),
        headers={"content-type": "text/plain"},
    )
    later = trade(client, ticket)

    assert not_json.status_code == 415
    assert envelope(not_json)["code"] == "UNSUPPORTED_MEDIA_TYPE"
    assert later.status_code == 200


# ---- A minute ----


def test_one_moment_before_a_ticket_expires_it_is_still_traded(a_caller):
    api, client = a_caller
    ticket = asked(api, client)
    api.clock.now += TICKET_TTL_SECONDS - 1

    assert trade(client, ticket).status_code == 200


def test_at_the_moment_a_ticket_expires_it_is_invalid(a_caller):
    api, client = a_caller
    ticket = asked(api, client)
    api.clock.now += TICKET_TTL_SECONDS

    response = trade(client, ticket)

    assert response.status_code == 401
    assert response.json() == INVALID_TICKET


def test_an_issue_first_drops_the_tickets_that_have_expired_so_the_store_stays_a_minute_wide(
    a_caller,
):
    api, client = a_caller
    for _ in range(3):
        asked(api, client)
    three = len(store_of(client))

    api.clock.now += TICKET_TTL_SECONDS - 1
    asked(api, client)
    inside_the_minute = len(store_of(client))

    api.clock.now += 1  # the first three expire now
    asked(api, client)
    the_minute_turned = len(store_of(client))

    api.clock.now += TICKET_TTL_SECONDS
    asked(api, client)
    a_minute_later = len(store_of(client))

    assert (three, inside_the_minute, the_minute_turned, a_minute_later) == (3, 4, 2, 1)


def test_a_ticket_of_another_app_is_refused_so_a_restart_forgets_them_all(api):
    with api.serving(without_token=True) as first:
        ticket = asked(api, first)

    with api.serving(without_token=True) as second:
        response = trade(second, ticket)

    assert response.status_code == 401
    assert response.json() == INVALID_TICKET


# ---- What a trade may carry ----


NOT_A_TICKET = [
    ("missing", {}),
    ("empty", {"ticket": ""}),
    ("a number", {"ticket": 7}),
    ("a list", {"ticket": ["a"]}),
    ("nothing at all", {"ticket": None}),
    ("257 characters", {"ticket": "x" * 257}),
]


@pytest.mark.parametrize(
    "body", [row[1] for row in NOT_A_TICKET], ids=[row[0] for row in NOT_A_TICKET]
)
def test_a_ticket_missing_empty_not_a_string_or_257_characters_is_422(api, body):
    with api.serving(without_token=True) as client:
        response = client.post("/api/token", json=body)

    assert response.status_code == 422
    assert envelope(response)["code"] == "VALIDATION_ERROR"


def test_a_ticket_of_256_characters_is_well_formed_so_it_is_401_and_not_422(api):
    with api.serving(without_token=True) as client:
        response = trade(client, "x" * 256)

    assert response.status_code == 401
    assert response.json() == INVALID_TICKET


def test_a_body_over_the_limit_is_413_at_the_door_and_on_the_route_as_on_answers(api):
    # A valid request of exactly 100 bytes; JSON lets blank follow the value.
    of_the_limit = json.dumps({"ticket": "x" * 43}).ljust(100).encode()

    with api.serving(api.settings(max_body_bytes=100), without_token=True) as client:
        at_the_door = client.post("/api/token", content=b"x" * 101, headers=JSON)
        on_the_route = client.post(
            "/api/token", content=iter([b"x" * 101]), headers=JSON
        )
        let_through = client.post(
            "/api/token", content=iter([of_the_limit]), headers=JSON
        )

    assert at_the_door.json() == TOO_LARGE
    assert on_the_route.json() == TOO_LARGE  # the envelope and not a plain-text 413
    assert let_through.status_code == 401  # the count lets exactly the limit through
    assert let_through.json() == INVALID_TICKET  # and the ticket is nobody's


# ---- Written nowhere ----


def test_a_ticket_is_written_nowhere_under_the_data_directory(a_caller):
    api, client = a_caller
    before = under(api.data_dir)
    ticket = asked(api, client)
    after_the_issue = under(api.data_dir)
    trade(client, ticket)
    after_the_trade = under(api.data_dir)

    assert before == after_the_issue == after_the_trade == ["api-token"]
    assert ticket not in (api.data_dir / "api-token").read_text()


# ---- The store alone ----


def test_the_store_reads_the_process_clock_unless_it_is_given_one():
    assert TicketStore().clock is time.monotonic


def test_the_store_trades_a_ticket_once_and_only_while_it_is_outstanding():
    store = TicketStore(Clock())
    assert not store.redeem("x" * 43)  # nobody asked for this one

    ticket = store.issue()
    assert len(store) == 1
    assert store.redeem(ticket) is True
    assert store.redeem(ticket) is False
    assert len(store) == 0


def test_the_store_keeps_the_digest_of_a_ticket_and_never_its_text():
    store = TicketStore(Clock())

    ticket = store.issue()

    held = repr(vars(store))
    assert ticket not in held
    assert hashlib.sha256(ticket.encode()).hexdigest() in held
