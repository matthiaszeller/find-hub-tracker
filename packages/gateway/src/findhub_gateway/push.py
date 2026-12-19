"""Push channel interface and the watchdog that keeps it alive."""

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

from findhub_contract import HealthStatus, PushHealth

from findhub_gateway.settings import GatewaySettings

log = logging.getLogger(__name__)

RESTART_TIMEOUT_S = 30
RESTART_BACKOFF_START_S = 30


def utcnow() -> datetime:
    """Current time as aware UTC."""
    return datetime.now(UTC)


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


class PushWatchdog:
    """Escalating supervision of a ``PushChannel``: nudge, restart, then give up."""

    def __init__(
        self,
        channel_getter: Callable[[], PushChannel | None],
        settings: GatewaySettings,
        *,
        on_give_up: Callable[[], None],
        mono: Callable[[], float] = time.monotonic,
        wall: Callable[[], datetime] = utcnow,
    ) -> None:
        self._get = channel_getter
        self._s = settings
        self._on_give_up = on_give_up
        self._mono = mono
        self._wall = wall
        self._snapshot: PushSnapshot | None = None
        self._unhealthy_since: float | None = None
        self._first_check_at: float | None = None
        self._seen_healthy = False
        self._next_restart_at = 0.0
        self._backoff_s: float = RESTART_BACKOFF_START_S
        self._gave_up = False
        self._restarts = 0
        self._wake = asyncio.Event()

    async def run(self) -> None:
        """Check forever; ``report_failure`` wakes the sleep early."""
        while True:
            try:
                await self.check_once()
            except Exception:
                log.exception("push watchdog check failed")
            self._wake.clear()
            try:
                async with asyncio.timeout(self._s.push_check_interval_s):
                    await self._wake.wait()
            except TimeoutError:
                pass

    def report_failure(self) -> None:
        """The locate path saw a push problem; run the next check now."""
        self._wake.set()

    def is_ready(self) -> bool:
        return self._snapshot is not None and self._snapshot.healthy

    async def check_once(self) -> None:
        channel = self._get()
        if channel is None:
            self._snapshot = None
            return
        snap = channel.snapshot()
        self._snapshot = snap
        now = self._mono()
        if self._first_check_at is None:
            self._first_check_at = now
        if snap.healthy:
            self._seen_healthy = True
            self._unhealthy_since = None
            self._backoff_s = RESTART_BACKOFF_START_S
            self._next_restart_at = 0.0
            self._gave_up = False
            return
        if self._unhealthy_since is None:
            self._unhealthy_since = now
        if not self._seen_healthy and now - self._first_check_at < self._s.push_startup_grace_s:
            return  # startup grace: the listener may still be coming up
        age = now - self._unhealthy_since
        if age >= self._s.push_nudge_after_s:
            channel.nudge()
        if (
            not snap.supervisor_running or age >= self._s.push_restart_after_s
        ) and now >= self._next_restart_at:
            await self._restart(channel, now)
        if age >= self._s.push_exit_after_s and not self._gave_up:
            self._gave_up = True
            log.error("push channel unhealthy for %.0f s; giving up and exiting", age)
            self._on_give_up()

    async def _restart(self, channel: PushChannel, now: float) -> None:
        self._restarts += 1
        self._next_restart_at = now + self._backoff_s
        self._backoff_s = min(self._backoff_s * 2, self._s.push_restart_backoff_max_s)
        log.warning("restarting push channel (attempt %d)", self._restarts)
        try:
            async with asyncio.timeout(RESTART_TIMEOUT_S):
                await channel.restart()
        except Exception:
            log.exception("push channel restart failed")

    def push_health(self) -> PushHealth:
        snap = self._snapshot
        last = (
            self._wall() - timedelta(seconds=snap.seconds_since_activity)
            if snap is not None and snap.seconds_since_activity is not None
            else None
        )
        return PushHealth(
            connected=snap is not None and snap.healthy,
            last_message_at=last,
            restarts=self._restarts,
        )

    def status(self) -> HealthStatus:
        """Push part only: ok, degraded, or down once the watchdog gave up."""
        if self._gave_up:
            return HealthStatus.DOWN
        return HealthStatus.OK if self.is_ready() else HealthStatus.DEGRADED
