"""The fork's FCM receiver as a ``PushChannel``, plus a proxy that sees pushes arrive."""

import asyncio
import logging
import threading
from collections.abc import Callable
from typing import Any

from findhub_gateway.google.bootstrap import fork_module
from findhub_gateway.google.session import GoogleSession
from findhub_gateway.services import PushSnapshot

_LOGGER = logging.getLogger(__name__)
_STOP_TIMEOUT_S = 10
_ENTRY_ID = ""  # the standalone setup initialises the receiver for entry ""


class PushNotStartedError(RuntimeError):
    """The push channel has no receiver: not started yet, failed to start, or stopped."""


class ReceiverProxy:
    """Stands in for the receiver towards the fork's locate code and records pushes.

    Implements the two methods of ``FcmReceiverProtocol``; everything else is forwarded.
    The receiver may invoke callbacks from a worker thread, hence the lock.
    """

    def __init__(self, receiver: Any) -> None:
        self._receiver = receiver
        self._lock = threading.Lock()
        self._seen: dict[str, bool] = {}

    async def async_register_for_location_updates(
        self, device_id: str, callback: Callable[[str, str], None]
    ) -> str | None:
        """Register ``callback`` wrapped so that its first call marks a push as seen."""

        def wrapped(canonic_id: str, payload: str) -> None:
            with self._lock:
                self._seen[device_id] = True
            callback(canonic_id, payload)

        token: str | None = await self._receiver.async_register_for_location_updates(
            device_id, wrapped
        )
        return token

    async def async_unregister_for_location_updates(self, device_id: str) -> None:
        await self._receiver.async_unregister_for_location_updates(device_id)

    def begin(self, device_id: str) -> None:
        """Start a locate: forget any push seen earlier for the device."""
        with self._lock:
            self._seen[device_id] = False

    def push_seen(self, device_id: str) -> bool:
        """Whether a push arrived for the device since ``begin``."""
        with self._lock:
            return self._seen.get(device_id, False)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._receiver, name)


class FcmPushChannel:
    """``PushChannel`` over the fork's ``FcmReceiverHA``, set up as the fork's CLI does."""

    def __init__(self, session: GoogleSession) -> None:
        self._session = session
        self._receiver: Any = None
        self._proxy: ReceiverProxy | None = None

    @property
    def proxy(self) -> ReceiverProxy:
        """The receiver proxy; only valid after ``start``."""
        if self._proxy is None:
            raise PushNotStartedError("push channel not started")
        return self._proxy

    async def start(self) -> None:
        """Open the session if needed, create the receiver, install the proxy as the provider."""
        if not self._session.is_open:
            await self._session.open()
        receiver = await self._session.main._setup_fcm_receiver(self._session.cache)
        proxy = ReceiverProxy(receiver)
        location_request = fork_module("NovaApi.ExecuteAction.LocateTracker.location_request")
        location_request.register_fcm_receiver_provider(lambda entry_id=None: proxy)
        self._receiver = receiver
        self._proxy = proxy

    async def stop(self) -> None:
        """Stop the receiver, bounded."""
        receiver, self._receiver = self._receiver, None
        self._proxy = None
        if receiver is None:
            return
        try:
            async with asyncio.timeout(_STOP_TIMEOUT_S):
                await receiver.async_stop()
        except Exception:
            _LOGGER.warning("stopping the FCM receiver failed", exc_info=True)

    def snapshot(self) -> PushSnapshot:
        """Health of entry ``""``; a missing snapshot counts as unhealthy."""
        unhealthy = PushSnapshot(
            healthy=False, supervisor_running=False, seconds_since_activity=None
        )
        if self._receiver is None:
            return unhealthy
        data = self._receiver.get_health_snapshots().get(_ENTRY_ID)
        if not data:
            return unhealthy
        age = data.get("seconds_since_last_activity")
        return PushSnapshot(
            healthy=bool(data.get("healthy")),
            supervisor_running=bool(data.get("supervisor_running")),
            seconds_since_activity=float(age) if isinstance(age, int | float) else None,
        )

    def nudge(self) -> None:
        """Wake the receiver's supervisor so it reconnects now."""
        if self._receiver is not None:
            self._receiver.nudge_retry(_ENTRY_ID)

    async def restart(self) -> None:
        """Stop and start the receiver."""
        await self.stop()
        await self.start()
