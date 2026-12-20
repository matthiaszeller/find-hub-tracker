"""Interfaces the services need from the outside world."""

from typing import Protocol

from findhub_tracker.domain.notifications import Notification


class Notifier(Protocol):
    """Delivers notifications somewhere."""

    async def send(self, n: Notification) -> None:
        """Deliver one notification.

        Raises:
            NotificationFailed: Delivery failed; the cycle logs it and sends the rest.
                Anything else is a bug and ends the cycle.
        """
        ...
