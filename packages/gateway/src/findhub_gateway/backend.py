"""The seam between API logic and Google (fake or real)."""

from typing import Protocol

from findhub_contract import AuthState, Device, LocationReport

from findhub_gateway.push import PushChannel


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
