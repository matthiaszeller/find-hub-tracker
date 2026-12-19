"""The tracker service: one polling cycle, and the loop that repeats it."""

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from findhub_contract import AuthState, Device, GatewayError, Health, HealthStatus, LocateResult

from findhub_tracker.domain import DeviceInfo, DomainEvent, LocationFix, fix_from_report
from findhub_tracker.heartbeat import Heartbeat
from findhub_tracker.notify import Notifier, notification_for
from findhub_tracker.rules import HealthRules, locatable, movement
from findhub_tracker.settings import TrackerSettings
from findhub_tracker.source import LocationSource
from findhub_tracker.store import Store

_log = logging.getLogger(__name__)

_PRUNE_EVERY = timedelta(hours=24)


def utcnow() -> datetime:
    """The current time as an aware UTC datetime."""
    return datetime.now(UTC)


@dataclass(frozen=True)
class CycleReport:
    """What one cycle did."""

    started_at: datetime
    healthy: bool
    located: int
    failed: int
    new_fixes: int
    events: int


type _Outcome = LocateResult | GatewayError


class TrackerService:
    """Polls the gateway, stores fixes, and turns changes into notifications."""

    def __init__(
        self,
        *,
        source: LocationSource,
        store: Store,
        notifier: Notifier,
        heartbeat: Heartbeat | None,
        settings: TrackerSettings,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._source = source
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

    async def run_cycle(self) -> CycleReport:
        """Run one polling cycle. Gateway failures are handled; others propagate."""
        at = self._now()
        events: list[DomainEvent] = []
        await self._maybe_prune(at)

        health = await self._health()
        healthy = (
            health is not None
            and health.status is HealthStatus.OK
            and health.auth.state is AuthState.OK
        )
        devices: list[Device] | None = None
        devices_error: str | None = None
        if locatable(health):
            try:
                devices = await self._source.devices()
            except GatewayError as e:
                _log.warning("listing devices failed", exc_info=True)
                devices_error = e.code
                healthy = False
        events += self._rules.on_cycle_health(health, at, devices_error=devices_error)
        located = failed = new_fixes = 0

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
                if isinstance(outcome, GatewayError):
                    failed += 1
                    events += self._rules.on_locate_error(info.id, info.name, outcome.code, at)
                    continue
                located += 1
                inserted, moved = await self._persist(info, outcome, at)
                new_fixes += inserted
                events += self._rules.on_locate_ok(info.id, info.name, at)
                if moved is not None:
                    events.append(moved)

        await self._notify(events)
        if self._heartbeat is not None:
            await self._heartbeat.ping(ok=healthy)
        return CycleReport(
            started_at=at,
            healthy=healthy,
            located=located,
            failed=failed,
            new_fixes=new_fixes,
            events=len(events),
        )

    async def run_forever(self, stop: asyncio.Event) -> None:
        """Run cycles at a fixed rate until ``stop`` is set."""
        loop = asyncio.get_running_loop()
        interval = self._settings.poll_interval_s
        while not stop.is_set():
            started = loop.time()
            try:
                await self.run_cycle()
            except Exception:
                _log.exception("cycle failed")
                if self._heartbeat is not None:
                    await self._heartbeat.ping(ok=False)
            # Fixed rate; an overrunning cycle starts the next one at once (no backlog).
            delay = max(0.0, started + interval - loop.time())
            try:
                async with asyncio.timeout(delay):
                    await stop.wait()
            except TimeoutError:
                pass

    async def _health(self) -> Health | None:
        try:
            return await self._source.health()
        except GatewayError:
            _log.warning("gateway health check failed", exc_info=True)
            return None

    async def _locate_all(self, device_ids: list[str]) -> dict[str, _Outcome]:
        sem = asyncio.Semaphore(self._settings.locate_concurrency)
        outcomes: dict[str, _Outcome] = {}

        async def one(device_id: str) -> None:
            async with sem:
                try:
                    outcomes[device_id] = await self._source.locate(device_id)
                except GatewayError as e:
                    _log.warning("locate %s failed: %s", device_id, e.code)
                    outcomes[device_id] = e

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
        self._last_prune = at
        cutoff = at - timedelta(days=self._settings.retention_days)
        try:
            deleted = await asyncio.to_thread(self._store.prune, cutoff)
        except Exception:
            _log.exception("pruning failed")
        else:
            _log.info("pruned %d old fixes", deleted)
