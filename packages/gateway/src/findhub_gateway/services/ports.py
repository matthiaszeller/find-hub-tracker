"""The seams of the services: the Google backend and its push channel."""

from dataclasses import dataclass
from typing import Protocol

from findhub_contract import AuthState, Device, LocationReport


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


class Backend(Protocol):
    """What the API needs from Google. Methods raise ``errors.ProblemError`` only."""

    async def start(self) -> None: ...

    async def stop(self) -> None: ...

    def auth_state(self) -> AuthState: ...

    def push_channel(self) -> PushChannel | None:
        """The push channel, or ``None`` while auth is not ok."""
        ...

    async def list_devices(self) -> list[Device]: ...

    async def locate(self, device_id: str, name: str) -> list[LocationReport]:
        """Locate a device; unbounded, the caller applies the deadline."""
        ...
