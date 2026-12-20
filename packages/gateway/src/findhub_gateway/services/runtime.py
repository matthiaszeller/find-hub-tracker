"""The built services of one gateway process and the run of their background work."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from findhub_gateway.services.devices import DeviceCatalog
from findhub_gateway.services.locate import LocateService
from findhub_gateway.services.ports import Backend
from findhub_gateway.services.watchdog import PushWatchdog

log = logging.getLogger(__name__)

# Covers the receiver's worst-case stop (a late setup wait plus ``async_stop``, 2 x 5 s in
# ``google.fcm``) and then the session close, with margin; services cannot import google.
STOP_TIMEOUT_S = 15


@dataclass(frozen=True)
class GatewayServices:
    """What the API serves from; built once by ``app.wiring``."""

    backend: Backend
    watchdog: PushWatchdog
    catalog: DeviceCatalog
    locator: LocateService
    start_timeout_s: float

    @asynccontextmanager
    async def running(self) -> AsyncIterator[None]:
        """Start the backend and the watchdog; stop both on exit.

        A backend start that fails or hangs is logged and does not stop the gateway: the
        watchdog takes over and retries.
        """
        try:
            async with asyncio.timeout(self.start_timeout_s):
                await self.backend.start()
        except Exception:  # includes the timeout
            log.exception("backend start failed; the push watchdog will retry")
        await self.watchdog.check_once()
        watchdog_task = asyncio.create_task(self.watchdog.run(), name="push-watchdog")
        try:
            yield
        finally:
            watchdog_task.cancel()
            await asyncio.gather(watchdog_task, return_exceptions=True)
            try:
                async with asyncio.timeout(STOP_TIMEOUT_S):
                    await self.backend.stop()
            except Exception:
                log.exception("backend stop failed")
