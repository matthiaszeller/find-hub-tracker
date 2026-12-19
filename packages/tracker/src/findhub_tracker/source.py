"""The tracker's view of the gateway: a small protocol and its HTTP implementation."""

from typing import Protocol

from findhub_contract import Device, GatewayClient, Health, LocateResult


class LocationSource(Protocol):
    """Where the tracker gets devices and locations from."""

    async def health(self) -> Health:
        """Return gateway health. Raises ``GatewayUnreachable``."""
        ...

    async def devices(self, *, refresh: bool = False) -> list[Device]:
        """List devices; ``refresh`` asks the gateway to re-fetch its list first.

        Raises ``GatewayError`` subclasses.
        """
        ...

    async def locate(self, device_id: str) -> LocateResult:
        """Locate one device. Raises ``GatewayError`` subclasses."""
        ...


class GatewaySource(LocationSource):
    """``LocationSource`` backed by a ``GatewayClient``."""

    def __init__(self, client: GatewayClient, *, locate_timeout_s: int) -> None:
        self._client = client
        self._locate_timeout_s = locate_timeout_s

    async def health(self) -> Health:
        """Fetch gateway health."""
        return await self._client.health()

    async def devices(self, *, refresh: bool = False) -> list[Device]:
        """List the gateway's devices."""
        return await self._client.devices(refresh=refresh)

    async def locate(self, device_id: str) -> LocateResult:
        """Locate a device with the configured gateway-side timeout."""
        return await self._client.locate(device_id, timeout_s=self._locate_timeout_s)
