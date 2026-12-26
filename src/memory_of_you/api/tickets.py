"""The ticket store: what a caller with the token asks for and the page trades once for the token. Held in memory alone, and only here."""

import hashlib
import secrets
import time
from collections.abc import Callable

TICKET_TTL_SECONDS = 60
TICKET_BYTES = 32


def _digest(ticket: str) -> str:
    return hashlib.sha256(ticket.encode("utf-8")).hexdigest()


class TicketStore:
    """The tickets asked for and not traded yet, in memory alone.

    Each is kept as the hex of its SHA-256, never as its text, with the
    moment it expires on the clock the store was given. A trade is a
    removal: one request gets the token for a ticket, and any later one gets
    nothing. Nothing here is written anywhere, and a store made anew, at a
    restart, holds nothing.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock  # an attribute, so that a test can turn it
        self._outstanding: dict[
            str, float
        ] = {}  # the digest of a ticket → when it expires

    def __len__(self) -> int:
        """How many tickets can still be traded."""
        return len(self._outstanding)

    def issue(self) -> str:
        """A new ticket, good until `TICKET_TTL_SECONDS` have passed; those that expired are dropped first, so the store is never larger than the last minute's asks."""
        now = self.clock()
        for digest, expires in list(self._outstanding.items()):
            if expires <= now:
                del self._outstanding[digest]
        ticket = secrets.token_urlsafe(TICKET_BYTES)
        self._outstanding[_digest(ticket)] = now + TICKET_TTL_SECONDS
        return ticket

    def redeem(self, ticket: str) -> bool:
        """Whether `ticket` was good at this moment; a yes takes it out, so it is good once."""
        digest = _digest(ticket)
        expires = self._outstanding.get(digest)
        if expires is None or self.clock() >= expires:
            return False
        del self._outstanding[digest]
        return True
