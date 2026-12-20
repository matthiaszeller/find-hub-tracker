"""A notifier that writes to the log (satisfies ``services.ports.Notifier`` structurally)."""

import logging

from findhub_tracker.domain.notifications import Notification

_log = logging.getLogger("findhub_tracker.notify")


class LogNotifier:
    """Logs each notification; high priority at WARNING, the rest at INFO."""

    async def send(self, n: Notification) -> None:
        """Log the notification."""
        level = logging.WARNING if n.priority == "high" else logging.INFO
        _log.log(level, "%s: %s%s", n.title, n.body, f" ({n.url})" if n.url else "")
