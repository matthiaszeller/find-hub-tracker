"""Push channel interface (P4 adds the watchdog)."""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class PushSnapshot:
    """Point-in-time health of the push channel."""

    healthy: bool
    supervisor_running: bool
    seconds_since_activity: float | None


class PushChannel(Protocol):
    """The FCM listener as seen by the gateway."""

    def snapshot(self) -> PushSnapshot: ...

    def nudge(self) -> None: ...

    async def restart(self) -> None:
        """Stop and start the listener; may raise; bounded by the caller."""
        ...
