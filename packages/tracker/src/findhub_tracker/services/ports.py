"""Interfaces the services need from the outside world."""

from typing import Protocol

from findhub_tracker.domain.notifications import Notification


class Notifier(Protocol):
    """Delivers notifications somewhere."""

    async def send(self, n: Notification) -> None:
        """Deliver one notification."""
        ...
