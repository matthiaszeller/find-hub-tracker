"""TrackerService tests: fake source, recording notifier, in-memory store."""

import asyncio
from datetime import timedelta
from typing import Any

import pytest
from fakes import T0, FakeSource, FixedClock, RecordingNotifier, make_health
from findhub_contract import (
    AuthState,
    Device,
    GatewayError,
    GatewayUnreachable,
    Health,
    HealthStatus,
    LocateResult,
    LocationReport,
    ProblemCode,
    ReportSource,
    ReportStatus,
)

from findhub_tracker.service import TrackerService, utcnow
from findhub_tracker.settings import TrackerSettings
from findhub_tracker.store import Store

DEV = Device(id="d1", name="Phone")


def report(minutes: int = 0, lat: float = 50.0) -> LocationReport:
    return LocationReport(
        observed_at=T0 + timedelta(minutes=minutes),
        latitude=lat,
        longitude=8.0,
        accuracy_m=5.0,
        source=ReportSource.OWN,
        status=ReportStatus.LAST_KNOWN,
    )


def result(*reports: LocationReport) -> LocateResult:
    return LocateResult(device_id="d1", requested_at=T0, completed_at=T0, reports=list(reports))


class TwoCycles(FakeSource):
    """Sets ``second`` when the second cycle starts."""

    def __init__(self, **kw: Any) -> None:
        super().__init__(**kw)
        self.second = asyncio.Event()

    async def health(self) -> Health:
        try:
            return await super().health()
        finally:
            if self.health_calls >= 2:
                self.second.set()


class Env:
    def __init__(self, source: FakeSource, *, notifier: RecordingNotifier | None = None) -> None:
        self.clock = FixedClock()
        self.store = Store.from_url("sqlite://")
        self.notifier = notifier or RecordingNotifier()
        self.settings = TrackerSettings(_env_file=None, poll_interval_s=0.05)
        self.service = TrackerService(
            source=source,
            store=self.store,
            notifier=self.notifier,
            heartbeat=None,
            settings=self.settings,
            now=self.clock,
        )

    def titles(self) -> list[str]:
        return [n.title for n in self.notifier.sent]


def source_with(*scripted: LocateResult | Exception, **kw: object) -> FakeSource:
    return FakeSource(devices=[[DEV]], locate_results={"d1": list(scripted)}, **kw)  # type: ignore[arg-type]


async def test_move_emits_one_notification() -> None:
    env = Env(source_with(result(report(0)), result(report(10, lat=50.1))))
    r1 = await env.service.run_cycle()
    assert (r1.located, r1.new_fixes, r1.events, r1.healthy) == (1, 1, 0, True)
    env.clock.advance(minutes=5)
    r2 = await env.service.run_cycle()
    assert r2.events == 1
    assert env.titles() == ["Phone moved"]


async def test_same_report_twice_stores_one_fix() -> None:
    env = Env(source_with(result(report(0))))
    await env.service.run_cycle()
    r2 = await env.service.run_cycle()
    assert r2.new_fixes == 0
    assert len(env.store.history("d1")) == 1
    assert env.notifier.sent == []


async def test_auth_required_skips_locates_and_alerts_once() -> None:
    src = source_with(result(report()), health=[make_health(HealthStatus.DOWN, AuthState.MISSING)])
    env = Env(src)
    r1 = await env.service.run_cycle()
    await env.service.run_cycle()
    assert src.devices_calls == 0
    assert src.locate_calls == {}
    assert not r1.healthy
    assert len(env.notifier.sent) == 1


async def test_gateway_down_then_recovered() -> None:
    src = source_with(
        result(report()),
        health=[GatewayUnreachable(), GatewayUnreachable(), make_health()],
    )
    env = Env(src)
    await env.service.run_cycle()
    assert env.notifier.sent == []
    await env.service.run_cycle()
    assert len(env.notifier.sent) == 1
    await env.service.run_cycle()
    assert len(env.notifier.sent) == 2
    assert src.devices_calls == 1


async def test_odd_gateway_error_on_health_counts_as_unreachable() -> None:
    env = Env(source_with(result(report()), health=[GatewayError("weird")]))
    r = await env.service.run_cycle()
    assert not r.healthy


async def test_three_timeouts_emit_locate_failing() -> None:
    timeout = GatewayError(ProblemCode.LOCATE_TIMEOUT)
    env = Env(source_with(timeout))
    reports = [await env.service.run_cycle() for _ in range(3)]
    assert [r.failed for r in reports] == [1, 1, 1]
    assert [r.events for r in reports] == [0, 0, 1]
    assert len(env.notifier.sent) == 1


async def test_devices_failure_is_unhealthy_cycle() -> None:
    src = FakeSource(devices=[GatewayUnreachable()])
    r = await Env(src).service.run_cycle()
    assert not r.healthy
    assert r.located == 0


async def test_failing_notifier_does_not_stop_cycle() -> None:
    env = Env(
        source_with(result(report(0)), result(report(10, lat=50.1))),
        notifier=RecordingNotifier(fail=True),
    )
    await env.service.run_cycle()
    r = await env.service.run_cycle()
    assert r.events == 1
    assert len(env.notifier.sent) == 1


async def test_prune_runs_once_per_24h() -> None:
    env = Env(source_with(result(report())))
    calls: list[object] = []
    real = env.store.prune
    env.store.prune = lambda t: calls.append(t) or real(t)  # type: ignore[method-assign]
    await env.service.run_cycle()
    await env.service.run_cycle()
    assert len(calls) == 1
    env.clock.advance(hours=23)
    await env.service.run_cycle()
    assert len(calls) == 1
    env.clock.advance(hours=1)
    await env.service.run_cycle()
    assert len(calls) == 2


async def test_run_forever_cycles_and_stops_promptly() -> None:
    src = TwoCycles(devices=[[DEV]], locate_results={"d1": [result(report())]})
    second_cycle = src.second
    env = Env(src)
    stop = asyncio.Event()
    task = asyncio.create_task(env.service.run_forever(stop))
    async with asyncio.timeout(1):
        await second_cycle.wait()
    stop.set()
    async with asyncio.timeout(1):
        await task


async def test_run_forever_survives_unexpected_exception() -> None:
    src = TwoCycles(
        health=[RuntimeError("boom")], devices=[[DEV]], locate_results={"d1": [result(report())]}
    )
    second_cycle = src.second
    env = Env(src)
    stop = asyncio.Event()
    task = asyncio.create_task(env.service.run_forever(stop))
    async with asyncio.timeout(1):
        await second_cycle.wait()
    stop.set()
    async with asyncio.timeout(1):
        await task


async def test_run_forever_does_not_swallow_cancellation() -> None:
    env = Env(source_with(result(report())))
    task = asyncio.create_task(env.service.run_forever(asyncio.Event()))
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


def test_utcnow_is_aware_utc() -> None:
    assert utcnow().utcoffset() == timedelta(0)


async def test_devices_failing_with_ok_health_alerts_then_recovers() -> None:
    src = FakeSource(
        devices=[GatewayError(ProblemCode.UPSTREAM_ERROR)] * 2 + [[DEV]],
        locate_results={"d1": [result(report())]},
    )
    env = Env(src)
    await env.service.run_cycle()
    assert env.notifier.sent == []
    r = await env.service.run_cycle()
    assert not r.healthy
    assert len(env.notifier.sent) == 1
    r = await env.service.run_cycle()
    assert r.healthy
    assert len(env.notifier.sent) == 2
