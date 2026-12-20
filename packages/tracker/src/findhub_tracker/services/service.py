"""The tracker service: one polling cycle, and the loop that repeats it."""

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from findhub_contract import (
    AuthState,
    Device,
    GatewayClient,
    GatewayError,
    Health,
    HealthStatus,
    LocateResult,
)

from findhub_tracker.adapters.heartbeat import Heartbeat
from findhub_tracker.app.settings import TrackerSettings
from findhub_tracker.domain.events import DomainEvent
from findhub_tracker.domain.health import (
    TRACKER_ERROR_CODE,
    HealthRules,
    LocatePolicy,
    locatable,
    locate_policy,
)
from findhub_tracker.domain.models import DeviceInfo, LocationFix, fix_from_report
from findhub_tracker.domain.movement import movement
from findhub_tracker.domain.notifications import notification_for
from findhub_tracker.persistence.store import Store
from findhub_tracker.services.clock import utcnow
from findhub_tracker.services.ports import Notifier

_log = logging.getLogger(__name__)

_PRUNE_EVERY = timedelta(hours=24)


@dataclass(frozen=True)
class CycleReport:
    """What one cycle did."""

    started_at: datetime
    healthy: bool
    located: int
    failed: int
    new_fixes: int
    events: int
    skipped: bool = False
    """True if the gateway was not locatable (so probing ``/health`` may retry sooner).

    A failed device listing is not a skip: it stays on the regular schedule.
    """


def _skip_reason(health: Health | None) -> str:
    if health is None:
        return "gateway unreachable"
    if health.auth.state is not AuthState.OK:
        return f"auth {health.auth.state.value}"
    return f"gateway {health.status.value}"


async def _wait(stop: asyncio.Event, delay: float) -> None:
    """Sleep ``delay`` seconds, or until ``stop`` is set."""
    try:
        async with asyncio.timeout(delay):
            await stop.wait()
    except TimeoutError:
        pass


type _Outcome = LocateResult | GatewayError


def _unexpected_failure() -> GatewayError:
    """The failure recorded for a device whose locate or save raised something unexpected."""
    return GatewayError(TRACKER_ERROR_CODE, title="unexpected tracker error")


class TrackerService:
    """Polls the gateway, stores fixes, and turns changes into notifications."""

    def __init__(
        self,
        *,
        client: GatewayClient,
        store: Store,
        notifier: Notifier,
        heartbeat: Heartbeat | None,
        settings: TrackerSettings,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._client = client
        self._store = store
        self._notifier = notifier
        self._heartbeat = heartbeat
        self._settings = settings
        self._now = now
        self._rules = HealthRules(
            locate_fail_threshold=settings.locate_fail_threshold,
            gateway_down_after_cycles=settings.gateway_down_after_cycles,
        )
        self._last_prune: datetime | None = None
        self._refresh_devices = False

    async def run_cycle(self, *, early: bool = False) -> CycleReport:
        """Run one polling cycle.

        Gateway and per-device failures are handled. Other errors propagate, but the events
        decided so far are notified first.

        Args:
            early: Only affects the log line: the cycle was started by a successful probe.
        """
        at = self._now()
        events: list[DomainEvent] = []
        await self._maybe_prune(at)

        healthy = False
        can_locate = False
        health: Health | None = None
        devices_error: str | None = None
        located = failed = new_fixes = 0
        try:
            health = await self._health()
            healthy = (
                health is not None
                and health.status is HealthStatus.OK
                and health.auth.state is AuthState.OK
            )
            devices: list[Device] | None = None
            can_locate = locatable(health)
            if can_locate:
                try:
                    devices = await self._client.devices(refresh=self._refresh_devices)
                    self._refresh_devices = False
                except GatewayError as e:
                    _log.warning("listing devices failed", exc_info=True)
                    devices_error = e.code
                    healthy = False
            events += self._rules.on_cycle_health(health, at, devices_error=devices_error)

            if devices is not None:
                infos = [
                    DeviceInfo(
                        id=d.id,
                        name=d.name,
                        type=d.type,
                        manufacturer=d.manufacturer,
                        model=d.model,
                        last_listed_at=at,
                    )
                    for d in devices
                ]
                await asyncio.to_thread(self._store.upsert_devices, infos)
                outcomes = await self._locate_all([d.id for d in devices])
                for info in infos:
                    outcome = outcomes[info.id]
                    if isinstance(outcome, LocateResult):
                        try:
                            inserted, moved = await self._persist(info, outcome, at)
                        except Exception:
                            # A database problem, not a locate failure: no rule sees it, but
                            # the cycle is reported unhealthy.
                            _log.exception("saving fixes of %s failed", info.id)
                            failed += 1
                            healthy = False
                            continue
                        else:
                            located += 1
                            new_fixes += inserted
                            events += self._rules.on_locate_ok(info.id, info.name, at)
                            if moved is not None:
                                events.append(moved)
                            continue
                    failed += 1
                    if locate_policy(outcome.code) is LocatePolicy.COUNT_AND_REFRESH:
                        self._refresh_devices = True
                    events += self._rules.on_locate_error(info.id, info.name, outcome.code, at)

        finally:
            # Also on cancellation: decided events must not be lost.
            await self._notify(events)
        if self._heartbeat is not None:
            await self._heartbeat.ping(ok=healthy)
        prefix = "cycle (early, gateway recovered)" if early else "cycle"
        if not can_locate:
            _log.info("%s skipped: %s", prefix, _skip_reason(health))
        elif devices_error is not None:
            _log.info("%s: device list failed (%s)", prefix, devices_error)
        else:
            _log.info(
                "%s: located=%d failed=%d new_fixes=%d events=%d",
                prefix,
                located,
                failed,
                new_fixes,
                len(events),
            )
        return CycleReport(
            started_at=at,
            healthy=healthy,
            located=located,
            failed=failed,
            new_fixes=new_fixes,
            events=len(events),
            skipped=not can_locate,
        )

    async def run_forever(self, stop: asyncio.Event) -> None:
        """Run cycles at a fixed rate until ``stop`` is set.

        After a skipped cycle, ``GET /health`` is probed every ``retry_interval_s``; once the
        gateway is locatable a full cycle runs at once and the schedule restarts from it.
        Probes never feed the health rules, the notifier or the heartbeat.
        """
        loop = asyncio.get_running_loop()
        interval = self._settings.poll_interval_s
        retry = self._settings.retry_interval_s
        early = False
        while not stop.is_set():
            started = loop.time()
            skipped = False
            try:
                skipped = (await self.run_cycle(early=early)).skipped
            except Exception:
                _log.exception("cycle failed")
                if self._heartbeat is not None:
                    await self._heartbeat.ping(ok=False)
            # Fixed rate; an overrunning cycle starts the next one at once (no backlog).
            deadline = started + interval
            early = False
            if skipped and retry < interval:
                early = await self._probe_until(stop, deadline, retry)
            else:
                await _wait(stop, max(0.0, deadline - loop.time()))

    async def _probe_until(self, stop: asyncio.Event, deadline: float, retry: float) -> bool:
        """Probe health every ``retry`` seconds until ``deadline``; True if the gateway is up."""
        loop = asyncio.get_running_loop()
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0 or stop.is_set():
                return False
            await _wait(stop, min(retry, remaining))
            remaining = deadline - loop.time()
            if remaining <= 0 or stop.is_set():
                return False
            try:
                async with asyncio.timeout(remaining):
                    health = await self._client.health()
            except TimeoutError:
                return False
            except Exception as e:
                _log.debug("health probe failed: %r", e)
                continue
            if locatable(health):
                return True
            _log.debug("health probe: %s", _skip_reason(health))

    async def _health(self) -> Health | None:
        try:
            return await self._client.health()
        except GatewayError:
            _log.warning("gateway health check failed", exc_info=True)
            return None

    async def _locate_all(self, device_ids: list[str]) -> dict[str, _Outcome]:
        sem = asyncio.Semaphore(self._settings.locate_concurrency)
        outcomes: dict[str, _Outcome] = {}

        async def one(device_id: str) -> None:
            async with sem:
                try:
                    outcomes[device_id] = await self._client.locate(device_id)
                except GatewayError as e:
                    _log.warning("locate %s failed: %s", device_id, e.code)
                    outcomes[device_id] = e
                except Exception:
                    _log.exception("locate %s failed unexpectedly", device_id)
                    outcomes[device_id] = _unexpected_failure()

        async with asyncio.TaskGroup() as tg:
            for device_id in device_ids:
                tg.create_task(one(device_id))
        return outcomes

    async def _persist(
        self, info: DeviceInfo, result: LocateResult, at: datetime
    ) -> tuple[int, DomainEvent | None]:
        fixes = [fix_from_report(info.id, r, at) for r in result.reports]

        def work() -> tuple[LocationFix | None, int]:
            prev = self._store.last_fix(info.id, with_coordinates=True)
            return prev, self._store.save_fixes(fixes)

        prev, inserted = await asyncio.to_thread(work)
        with_coords = [f for f in fixes if f.has_coordinates]
        if not with_coords:
            return inserted, None
        newest = max(with_coords, key=lambda f: f.observed_at)
        moved = movement(
            prev,
            newest,
            device_name=info.name,
            threshold_m=self._settings.move_threshold_m,
            at=at,
        )
        return inserted, moved

    async def _notify(self, events: list[DomainEvent]) -> None:
        for event in events:
            try:
                await self._notifier.send(notification_for(event))
            except Exception:
                _log.exception("sending notification for %s failed", type(event).__name__)

    async def _maybe_prune(self, at: datetime) -> None:
        if self._last_prune is not None and at - self._last_prune < _PRUNE_EVERY:
            return
        cutoff = at - timedelta(days=self._settings.retention_days)
        try:
            deleted = await asyncio.to_thread(self._store.prune, cutoff)
        except Exception:
            _log.exception("pruning failed")
        else:
            self._last_prune = at
            _log.info("pruned %d old fixes", deleted)
