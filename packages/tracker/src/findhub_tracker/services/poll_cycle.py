"""One polling cycle: check the gateway, locate every device, store the fixes, notify."""

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from findhub_contract import Device, GatewayClient, GatewayError, Health, LocateResult
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel.ext.asyncio.session import AsyncSession

from findhub_tracker.adapters.heartbeat import Heartbeat
from findhub_tracker.domain.events import DomainEvent
from findhub_tracker.domain.health import (
    TRACKER_ERROR_CODE,
    HealthRules,
    LocatePolicy,
    locate_policy,
)
from findhub_tracker.domain.models import LocationFix, TrackedDevice
from findhub_tracker.domain.movement import movement
from findhub_tracker.domain.notifications import notification_for
from findhub_tracker.errors import NotificationFailed
from findhub_tracker.persistence import queries
from findhub_tracker.persistence.database import SessionFactory
from findhub_tracker.services.clock import utcnow
from findhub_tracker.services.cycle_report import CycleReport, CycleRun
from findhub_tracker.services.ports import Notifier
from findhub_tracker.services.retention import Retention

_log = logging.getLogger(__name__)

type _Outcome = LocateResult | GatewayError


@dataclass(frozen=True)
class _Saved:
    """What the write transaction did for one located device."""

    fixes: list[LocationFix]
    previous: LocationFix | None
    """The newest earlier fix with coordinates, read before this cycle's fixes were stored."""
    inserted: int


@dataclass(kw_only=True)
class PollCycle:
    """Polls the gateway, stores fixes, and turns changes into notifications.

    All network calls come first; the writes are then one transaction owned by the cycle.
    """

    client: GatewayClient
    sessions: SessionFactory
    notifier: Notifier
    heartbeat: Heartbeat | None
    rules: HealthRules
    retention: Retention
    locate_concurrency: int
    move_threshold_m: float
    now: Callable[[], datetime] = utcnow
    _refresh_devices: bool = field(default=False, init=False)
    """Ask the gateway to refresh its device list next time (a device was not found)."""

    async def run(self, *, early: bool = False) -> CycleReport:
        """Run one polling cycle.

        Gateway and per-device failures are handled. Other errors propagate, but the events
        decided so far are notified first.

        Args:
            early: Only affects the log line: the cycle was started by a successful probe.
        """
        run = CycleRun(at=self.now(), early=early)
        try:
            devices = await self._check_gateway(run)
            run.events += self.rules.on_cycle_health(
                run.health, run.at, devices_error=run.devices_error
            )
            if devices is not None:
                await self._poll_devices(run, devices)
        finally:
            # Also on cancellation: decided events must not be lost.
            await self._notify(run.events)
        await self.retention.prune_if_due(run.at)
        if self.heartbeat is not None:
            await self.heartbeat.ping(ok=run.healthy)
        run.log_summary()
        return run.report()

    async def _check_gateway(self, run: CycleRun) -> list[Device] | None:
        """Read the health and, if the gateway is locatable, the device list."""
        run.health = await self._health()
        if not run.can_locate:
            return None
        try:
            devices = await self.client.devices(refresh=self._refresh_devices)
        except GatewayError as e:
            _log.warning("listing devices failed", exc_info=True)
            run.devices_error = e.code
            return None
        self._refresh_devices = False
        return devices

    async def _health(self) -> Health | None:
        try:
            return await self.client.health()
        except GatewayError:
            _log.warning("gateway health check failed", exc_info=True)
            return None

    async def _poll_devices(self, run: CycleRun, devices: list[Device]) -> None:
        """Locate and store every device; feed the results to the rules."""
        infos = [TrackedDevice.from_listing(d, listed_at=run.at) for d in devices]
        outcomes = await self._locate_all([d.id for d in devices])
        saved = await self._save(infos, outcomes, run.at)
        run.saved = saved is not None
        for info in infos:
            outcome = outcomes[info.id]
            if isinstance(outcome, GatewayError):
                run.failed += 1
                run.events += self._on_locate_error(info, outcome, run.at)
            elif saved is None:
                run.failed += 1
            else:
                run.located += 1
                run.new_fixes += saved[info.id].inserted
                run.events += self._on_located(info, saved[info.id], run.at)

    async def _locate_all(self, device_ids: list[str]) -> dict[str, _Outcome]:
        """Locate the devices, ``locate_concurrency`` at a time; a failure never stops the rest."""
        sem = asyncio.Semaphore(self.locate_concurrency)

        async def one(device_id: str) -> None:
            async with sem:
                try:
                    outcomes[device_id] = await self.client.locate(device_id)
                except GatewayError as e:
                    _log.warning("locate %s failed: %s", device_id, e.code)
                    outcomes[device_id] = e
                except Exception:
                    # One device's bug must not cost the other devices their fixes: record it
                    # as a failed locate of this device only. Cancellation is a BaseException
                    # and passes through.
                    _log.exception("locate %s failed unexpectedly", device_id)
                    outcomes[device_id] = GatewayError(
                        TRACKER_ERROR_CODE, title="unexpected tracker error"
                    )

        outcomes: dict[str, _Outcome] = {}
        async with asyncio.TaskGroup() as tg:
            for device_id in device_ids:
                tg.create_task(one(device_id))
        return outcomes

    async def _save(
        self, devices: list[TrackedDevice], outcomes: dict[str, _Outcome], at: datetime
    ) -> dict[str, _Saved] | None:
        """Write the cycle's devices and fixes in one transaction, after all network calls.

        Returns:
            What was stored per located device, or ``None`` if the database failed, in which
            case nothing of the cycle was stored. That is a database problem, not a locate
            failure: no rule sees it, but the cycle is reported unhealthy.
        """
        saved: dict[str, _Saved] = {}
        try:
            async with self.sessions() as session, session.begin():
                await queries.upsert_devices(session, devices)
                for device in devices:
                    outcome = outcomes[device.id]
                    if isinstance(outcome, LocateResult):
                        saved[device.id] = await _save_fixes(session, device, outcome, at)
        except SQLAlchemyError:
            _log.exception("saving the cycle's fixes failed; none were stored")
            return None
        return saved

    def _on_locate_error(
        self, device: TrackedDevice, error: GatewayError, at: datetime
    ) -> list[DomainEvent]:
        if locate_policy(error.code) is LocatePolicy.COUNT_AND_REFRESH:
            self._refresh_devices = True
        return self.rules.on_locate_error(device.id, device.name, error.code, at)

    def _on_located(self, device: TrackedDevice, saved: _Saved, at: datetime) -> list[DomainEvent]:
        events = self.rules.on_locate_ok(device.id, device.name, at)
        with_coords = [f for f in saved.fixes if f.has_coordinates]
        if with_coords:
            moved = movement(
                saved.previous,
                max(with_coords, key=lambda f: f.observed_at),
                device_name=device.name,
                threshold_m=self.move_threshold_m,
                at=at,
            )
            if moved is not None:
                events.append(moved)
        return events

    async def _notify(self, events: list[DomainEvent]) -> None:
        for event in events:
            try:
                await self.notifier.send(notification_for(event))
            except NotificationFailed:
                _log.exception("sending notification for %s failed", type(event).__name__)


async def _save_fixes(
    session: AsyncSession, device: TrackedDevice, located: LocateResult, at: datetime
) -> _Saved:
    fixes = [
        LocationFix.from_report(r, device_id=device.id, received_at=at) for r in located.reports
    ]
    previous = await queries.find_last_fix(session, device.id, with_coordinates=True)
    return _Saved(fixes, previous, await queries.save_fixes(session, fixes))
