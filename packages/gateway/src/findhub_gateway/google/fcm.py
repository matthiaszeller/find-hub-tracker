"""The fork's FCM receiver as a ``PushChannel``, plus a proxy that sees pushes arrive."""

import asyncio
import logging
import threading
from collections.abc import Callable
from typing import Any, Final

from findhub_gateway.google.bootstrap import fork_module
from findhub_gateway.google.session import GoogleSession
from findhub_gateway.services import PushSnapshot

_LOGGER = logging.getLogger(__name__)
# Bounds each of the receiver stop's two waits; the backend stop (services.runtime) allows both.
RECEIVER_STOP_TIMEOUT_S: Final = 5.0
_ENTRY_ID = ""  # the standalone setup initialises the receiver for entry ""


class PushNotStartedError(RuntimeError):
    """The push channel has no receiver: not started yet, failed to start, or stopped."""


class ReceiverProxy:
    """Stands in for the receiver towards the fork's locate code and records pushes.

    Implements the two methods of ``FcmReceiverProtocol``. Everything else is forwarded to
    the receiver: the fork's locate code probes it for ``dead_token_push_generation`` and
    ``note_accepted_without_push``, and the capture script reads ``get_health_snapshots``.

    The push-seen flag is per device and is only right while one locate per device is in
    flight; ``LocateService`` guarantees that by coalescing. The receiver may invoke
    callbacks from a worker thread, hence the lock.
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
        # The fork's setup while it runs: a start cancelled by its timeout leaves it running,
        # and ``stop`` finishes and stops what it built.
        self._setup: asyncio.Future[Any] | None = None
        self._late_stops: set[asyncio.Task[None]] = set()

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
        self._setup = asyncio.ensure_future(
            self._session.main._setup_fcm_receiver(self._session.cache)
        )
        try:
            receiver = await asyncio.shield(self._setup)  # a cancel here must not abort the fork
        except Exception:
            self._setup = None
            raise
        self._setup = None
        proxy = ReceiverProxy(receiver)
        location_request = fork_module("NovaApi.ExecuteAction.LocateTracker.location_request")
        location_request.register_fcm_receiver_provider(lambda entry_id=None: proxy)
        self._receiver = receiver
        self._proxy = proxy

    async def stop(self) -> None:
        """Stop the receiver and unregister the provider; every wait is bounded."""
        receiver, self._receiver = self._receiver, None
        setup, self._setup = self._setup, None
        self._proxy = None
        try:
            if setup is not None:
                receiver = await self._finish_setup(setup)
            if self._session.is_open:  # the fork is loaded
                # After the setup: the fork registers its own raw receiver when it finishes.
                location_request = fork_module(
                    "NovaApi.ExecuteAction.LocateTracker.location_request"
                )
                location_request.unregister_fcm_receiver_provider()
            if receiver is not None:
                async with asyncio.timeout(RECEIVER_STOP_TIMEOUT_S):
                    await receiver.async_stop()
        except Exception:
            _LOGGER.warning("stopping the FCM receiver failed", exc_info=True)

    async def _finish_setup(self, setup: asyncio.Future[Any]) -> Any:
        """Wait for a setup left running by a cancelled start; ``None`` if it is still going.

        The wait does not cancel the setup. A setup that outlives it stops its receiver, once
        done, in a background task.
        """
        await asyncio.wait({setup}, timeout=RECEIVER_STOP_TIMEOUT_S)
        if setup.done():
            return setup.result()
        setup.add_done_callback(self._stop_late_receiver)
        return None

    def _stop_late_receiver(self, setup: asyncio.Future[Any]) -> None:
        if setup.cancelled() or setup.exception() is not None:
            return
        task = asyncio.ensure_future(self._stop_receiver(setup.result()))
        self._late_stops.add(task)  # a reference, so the task is not collected
        task.add_done_callback(self._late_stops.discard)

    @staticmethod
    async def _stop_receiver(receiver: Any) -> None:
        try:
            async with asyncio.timeout(RECEIVER_STOP_TIMEOUT_S):
                await receiver.async_stop()
        except Exception:
            _LOGGER.warning("stopping the late FCM receiver failed", exc_info=True)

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
