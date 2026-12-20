"""Device list cache with single-flight refresh."""

import asyncio
import time
from collections.abc import Callable

from findhub_contract import AuthState, Device, ProblemCode

from findhub_gateway.errors import AUTH_REQUIRED_DETAIL, ProblemError
from findhub_gateway.services.ports import Backend


class DeviceCatalog:
    """Caches ``Backend.list_devices`` for ``ttl_s`` seconds."""

    def __init__(
        self,
        backend: Backend,
        *,
        ttl_s: float,
        timeout_s: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._backend = backend
        self._ttl_s = ttl_s
        self._timeout_s = timeout_s
        self._clock = clock
        self._lock = asyncio.Lock()
        self._devices: list[Device] = []
        self._fetched_at: float | None = None
        self._generation = 0

    def _fresh(self) -> bool:
        return self._fetched_at is not None and self._clock() - self._fetched_at < self._ttl_s

    async def list(self, *, refresh: bool = False) -> list[Device]:
        """Return cached devices, fetching when stale or ``refresh``.

        Concurrent callers share one backend call. This is the one place that turns a
        credential state other than ``ok`` into ``auth_required``.
        """
        if self._backend.auth_state() is not AuthState.OK:
            raise ProblemError(ProblemCode.AUTH_REQUIRED, AUTH_REQUIRED_DETAIL)
        if not refresh and self._fresh():
            return list(self._devices)
        seen = self._generation
        async with self._lock:
            # Someone else refreshed while we waited for the lock: reuse their result.
            if self._generation != seen or (not refresh and self._fresh()):
                return list(self._devices)
            try:
                async with asyncio.timeout(self._timeout_s):
                    devices = await self._backend.list_devices()
            except TimeoutError:
                raise ProblemError(
                    ProblemCode.UPSTREAM_ERROR,
                    f"Device list took longer than {self._timeout_s:g} s",
                ) from None
            self._devices = list(devices)
            self._fetched_at = self._clock()
            self._generation += 1
            return list(self._devices)

    async def get(self, device_id: str) -> Device:
        """Find a device; a miss forces one refresh before ``DEVICE_NOT_FOUND``."""
        for device in await self.list():
            if device.id == device_id:
                return device
        for device in await self.list(refresh=True):
            if device.id == device_id:
                return device
        raise ProblemError(ProblemCode.DEVICE_NOT_FOUND, f"Unknown device {device_id!r}")
