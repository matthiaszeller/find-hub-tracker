"""TrackerService tests: fake gateway, recording notifier, in-memory store."""

import asyncio
import logging
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any

import pytest
from fakes import (
    T0,
    FakeGateway,
    FixedClock,
    RecordingHeartbeat,
    RecordingNotifier,
    make_health,
)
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
from sqlalchemy.exc import OperationalError
from sqlmodel.ext.asyncio.session import AsyncSession

from findhub_tracker.adapters.heartbeat import Heartbeat
from findhub_tracker.app.settings import TrackerSettings
from findhub_tracker.domain.models import LocationFix, TrackedDevice
from findhub_tracker.persistence import queries
from findhub_tracker.persistence.database import SessionFactory
from findhub_tracker.services.clock import utcnow
from findhub_tracker.services.service import TrackerService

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


class TwoCycles(FakeGateway):
    """Sets ``second`` when the second cycle starts."""

    def __init__(self, **kw: Any) -> None:
        super().__init__(**kw)
        self.second = asyncio.Event()

    def next_health(self) -> Health | Exception:
        try:
            return super().next_health()
        finally:
            if self.health_calls >= 2:
                self.second.set()


class Env:
    def __init__(
        self,
        gateway: FakeGateway,
        sessions: SessionFactory,
        *,
        notifier: RecordingNotifier | None = None,
        poll_interval_s: float = 0.05,
        retry_interval_s: float = 30,
        heartbeat: Heartbeat | None = None,
    ) -> None:
        self.clock = FixedClock()
        self.sessions = sessions
        self.notifier = notifier or RecordingNotifier()
        self.settings = TrackerSettings(
            _env_file=None, poll_interval_s=poll_interval_s, retry_interval_s=retry_interval_s
        )
        self.service = TrackerService(
            client=gateway.client(),
            sessions=sessions,
            notifier=self.notifier,
            heartbeat=heartbeat,
            settings=self.settings,
            now=self.clock,
        )

    async def fixes(self, device_id: str | None = None) -> list[LocationFix]:
        async with self.sessions() as session:
            return await queries.list_fixes(session, device_id)

    def titles(self) -> list[str]:
        return [n.title for n in self.notifier.sent]


def gateway_with(*scripted: LocateResult | Exception, **kw: object) -> FakeGateway:
    return FakeGateway(devices=[[DEV]], locate_results={"d1": list(scripted)}, **kw)  # type: ignore[arg-type]


async def test_move_emits_one_notification(sessions: SessionFactory) -> None:
    env = Env(gateway_with(result(report(0)), result(report(10, lat=50.1))), sessions)
    r1 = await env.service.run_cycle()
    assert (r1.located, r1.new_fixes, r1.events, r1.healthy) == (1, 1, 0, True)
    env.clock.advance(minutes=5)
    r2 = await env.service.run_cycle()
    assert r2.events == 1
    assert env.titles() == ["Phone moved"]


async def test_same_report_twice_stores_one_fix(sessions: SessionFactory) -> None:
    env = Env(gateway_with(result(report(0))), sessions)
    await env.service.run_cycle()
    r2 = await env.service.run_cycle()
    assert r2.new_fixes == 0
    assert len(await env.fixes("d1")) == 1
    assert env.notifier.sent == []


async def test_auth_required_skips_locates_and_alerts_once(sessions: SessionFactory) -> None:
    gw = gateway_with(result(report()), health=[make_health(HealthStatus.DOWN, AuthState.MISSING)])
    env = Env(gw, sessions)
    r1 = await env.service.run_cycle()
    await env.service.run_cycle()
    assert gw.devices_calls == 0
    assert gw.locate_calls == {}
    assert not r1.healthy
    assert len(env.notifier.sent) == 1


async def test_gateway_down_then_recovered(sessions: SessionFactory) -> None:
    gw = gateway_with(
        result(report()),
        health=[GatewayUnreachable(), GatewayUnreachable(), make_health()],
    )
    env = Env(gw, sessions)
    await env.service.run_cycle()
    assert env.notifier.sent == []
    await env.service.run_cycle()
    assert len(env.notifier.sent) == 1
    await env.service.run_cycle()
    assert len(env.notifier.sent) == 2
    assert gw.devices_calls == 1


async def test_odd_gateway_error_on_health_counts_as_unreachable(sessions: SessionFactory) -> None:
    env = Env(gateway_with(result(report()), health=[GatewayError("weird")]), sessions)
    r = await env.service.run_cycle()
    assert not r.healthy


async def test_three_timeouts_emit_locate_failing(sessions: SessionFactory) -> None:
    timeout = GatewayError(ProblemCode.LOCATE_TIMEOUT)
    env = Env(gateway_with(timeout), sessions)
    reports = [await env.service.run_cycle() for _ in range(3)]
    assert [r.failed for r in reports] == [1, 1, 1]
    assert [r.events for r in reports] == [0, 0, 1]
    assert len(env.notifier.sent) == 1


async def test_devices_failure_is_unhealthy_cycle(sessions: SessionFactory) -> None:
    gw = FakeGateway(devices=[GatewayUnreachable()])
    r = await Env(gw, sessions).service.run_cycle()
    assert not r.healthy
    assert r.located == 0


async def test_failing_notifier_does_not_stop_cycle(sessions: SessionFactory) -> None:
    env = Env(
        gateway_with(result(report(0)), result(report(10, lat=50.1))),
        sessions,
        notifier=RecordingNotifier(fail=True),
    )
    await env.service.run_cycle()
    r = await env.service.run_cycle()
    assert r.events == 1
    assert len(env.notifier.sent) == 1


async def test_prune_runs_once_per_24h(
    sessions: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = Env(gateway_with(result(report())), sessions)
    calls = _record_prunes(monkeypatch)
    await env.service.run_cycle()
    await env.service.run_cycle()
    assert len(calls) == 1
    env.clock.advance(hours=23)
    await env.service.run_cycle()
    assert len(calls) == 1
    env.clock.advance(hours=1)
    await env.service.run_cycle()
    assert len(calls) == 2


async def test_run_forever_cycles_and_stops_promptly(sessions: SessionFactory) -> None:
    gw = TwoCycles(devices=[[DEV]], locate_results={"d1": [result(report())]})
    second_cycle = gw.second
    env = Env(gw, sessions)
    stop = asyncio.Event()
    task = asyncio.create_task(env.service.run_forever(stop))
    async with asyncio.timeout(1):
        await second_cycle.wait()
    stop.set()
    async with asyncio.timeout(1):
        await task


async def test_run_forever_survives_unexpected_exception(sessions: SessionFactory) -> None:
    gw = TwoCycles(
        health=[RuntimeError("boom")], devices=[[DEV]], locate_results={"d1": [result(report())]}
    )
    second_cycle = gw.second
    env = Env(gw, sessions)
    stop = asyncio.Event()
    task = asyncio.create_task(env.service.run_forever(stop))
    async with asyncio.timeout(1):
        await second_cycle.wait()
    stop.set()
    async with asyncio.timeout(1):
        await task


async def test_run_forever_does_not_swallow_cancellation(sessions: SessionFactory) -> None:
    env = Env(gateway_with(result(report())), sessions)
    task = asyncio.create_task(env.service.run_forever(asyncio.Event()))
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


def test_utcnow_is_aware_utc() -> None:
    assert utcnow().utcoffset() == timedelta(0)


async def test_devices_failing_with_ok_health_alerts_then_recovers(
    sessions: SessionFactory,
) -> None:
    gw = FakeGateway(
        devices=[GatewayError(ProblemCode.UPSTREAM_ERROR)] * 2 + [[DEV]],
        locate_results={"d1": [result(report())]},
    )
    env = Env(gw, sessions)
    await env.service.run_cycle()
    assert env.notifier.sent == []
    r = await env.service.run_cycle()
    assert not r.healthy
    assert len(env.notifier.sent) == 1
    r = await env.service.run_cycle()
    assert r.healthy
    assert len(env.notifier.sent) == 2


def _degraded() -> Health:
    return make_health(HealthStatus.DEGRADED)


async def _until(predicate: Any) -> None:
    async with asyncio.timeout(1):
        while not predicate():  # noqa: ASYNC110
            await asyncio.sleep(0.005)


async def test_probe_triggers_early_cycle(
    caplog: pytest.LogCaptureFixture, sessions: SessionFactory
) -> None:
    caplog.set_level(logging.INFO, logger="findhub_tracker.services.service")
    gw = gateway_with(result(report()), health=[_degraded(), _degraded(), make_health()])
    env = Env(gw, sessions, poll_interval_s=30, retry_interval_s=0.01)
    stop = asyncio.Event()
    task = asyncio.create_task(env.service.run_forever(stop))
    await _until(lambda: gw.locate_calls.get("d1", 0) == 1)
    stop.set()
    async with asyncio.timeout(1):
        await task
    assert gw.health_calls == 4  # cycle, two probes (one degraded), then the early cycle
    messages = [
        r.getMessage() for r in caplog.records if r.name == "findhub_tracker.services.service"
    ]
    assert "cycle skipped: gateway degraded" in messages
    assert "cycle (early, gateway recovered): located=1 failed=0 new_fixes=1 events=0" in messages


async def test_probes_do_not_feed_rules(sessions: SessionFactory) -> None:
    gw = gateway_with(result(report()), health=[_degraded()])
    env = Env(gw, sessions, poll_interval_s=30, retry_interval_s=0.005)
    stop = asyncio.Event()
    task = asyncio.create_task(env.service.run_forever(stop))
    await _until(lambda: gw.health_calls >= 8)
    stop.set()
    async with asyncio.timeout(1):
        await task
    assert env.notifier.sent == []  # one regular cycle only; probes are not unhealthy cycles


async def test_down_gateway_alerts_after_regular_cycles(sessions: SessionFactory) -> None:
    gw = gateway_with(result(report()), health=[GatewayUnreachable()])
    env = Env(gw, sessions, poll_interval_s=0.05, retry_interval_s=0.005)
    stop = asyncio.Event()
    task = asyncio.create_task(env.service.run_forever(stop))
    await _until(lambda: len(env.notifier.sent) == 1)
    stop.set()
    async with asyncio.timeout(1):
        await task
    assert len(env.notifier.sent) == 1
    assert gw.health_calls > 2  # regular cycles plus probes


async def test_no_probing_when_retry_not_below_poll(sessions: SessionFactory) -> None:
    gw = gateway_with(result(report()), health=[_degraded()])
    env = Env(gw, sessions, poll_interval_s=0.05, retry_interval_s=0.05)
    stop = asyncio.Event()
    task = asyncio.create_task(env.service.run_forever(stop))
    await asyncio.sleep(0.12)
    stop.set()
    async with asyncio.timeout(1):
        await task
    assert gw.health_calls <= 3  # only regular cycles


async def test_stop_during_probing_is_prompt(sessions: SessionFactory) -> None:
    gw = gateway_with(result(report()), health=[_degraded()])
    env = Env(gw, sessions, poll_interval_s=30, retry_interval_s=0.01)
    stop = asyncio.Event()
    task = asyncio.create_task(env.service.run_forever(stop))
    await _until(lambda: gw.health_calls >= 3)
    stop.set()
    async with asyncio.timeout(0.5):
        await task


async def test_probe_errors_are_quiet_and_do_not_stop_probing(
    caplog: pytest.LogCaptureFixture, sessions: SessionFactory
) -> None:
    caplog.set_level(logging.INFO)
    gw = gateway_with(
        result(report()),
        health=[_degraded(), GatewayUnreachable(), RuntimeError("x"), make_health()],
    )
    env = Env(gw, sessions, poll_interval_s=30, retry_interval_s=0.005)
    stop = asyncio.Event()
    task = asyncio.create_task(env.service.run_forever(stop))
    await _until(lambda: gw.locate_calls.get("d1", 0) == 1)
    stop.set()
    async with asyncio.timeout(1):
        await task
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


async def test_cycle_summary_line(
    caplog: pytest.LogCaptureFixture, sessions: SessionFactory
) -> None:
    caplog.set_level(logging.INFO, logger="findhub_tracker.services.service")
    env = Env(gateway_with(result(report())), sessions)
    r = await env.service.run_cycle()
    assert not r.skipped
    lines = [m for m in (x.getMessage() for x in caplog.records) if m.startswith("cycle")]
    assert lines == ["cycle: located=1 failed=0 new_fixes=1 events=0"]


@pytest.mark.parametrize(
    ("health", "reason"),
    [
        ([make_health(HealthStatus.DOWN, AuthState.MISSING)], "auth missing"),
        ([GatewayUnreachable()], "gateway unreachable"),
        ([make_health(HealthStatus.DEGRADED)], "gateway degraded"),
    ],
)
async def test_skipped_cycle_line(
    caplog: pytest.LogCaptureFixture, health: list[Any], reason: str, sessions: SessionFactory
) -> None:
    caplog.set_level(logging.INFO, logger="findhub_tracker.services.service")
    r = await Env(gateway_with(result(report()), health=health), sessions).service.run_cycle()
    assert r.skipped
    lines = [m for m in (x.getMessage() for x in caplog.records) if m.startswith("cycle")]
    assert lines == [f"cycle skipped: {reason}"]


async def test_devices_failure_is_not_a_skip(sessions: SessionFactory) -> None:
    r = await Env(FakeGateway(devices=[GatewayUnreachable()]), sessions).service.run_cycle()
    assert not r.skipped


def _two_device_gateway() -> FakeGateway:
    other = Device(id="d2", name="Keys")
    ok2 = LocateResult(device_id="d2", requested_at=T0, completed_at=T0, reports=[report()])
    return FakeGateway(
        devices=[[DEV, other]],
        locate_results={"d1": [RuntimeError("boom")], "d2": [ok2]},
    )


async def test_unexpected_locate_error_is_that_devices_failure(
    caplog: pytest.LogCaptureFixture, sessions: SessionFactory
) -> None:
    env = Env(_two_device_gateway(), sessions)
    r = await env.service.run_cycle()
    assert (r.located, r.failed, r.new_fixes) == (1, 1, 1)
    assert any("d1" in rec.getMessage() and rec.exc_info for rec in caplog.records)
    # counted as tracker_error: the third failure alerts
    await env.service.run_cycle()
    await env.service.run_cycle()
    assert [(n.title, n.body) for n in env.notifier.sent] == [
        ("Cannot locate Phone", "3 failures in a row, last error: tracker_error")
    ]


def _database_error() -> OperationalError:
    return OperationalError("INSERT", {}, Exception("disk I/O error"))


def _record_prunes(monkeypatch: pytest.MonkeyPatch, *, fail_first: int = 0) -> list[object]:
    """Replace ``prune_fixes`` with a recording one that fails its first ``fail_first`` calls."""
    calls: list[object] = []
    real = queries.prune_fixes

    async def prune(session: AsyncSession, older_than: datetime) -> int:
        calls.append(older_than)
        if len(calls) <= fail_first:
            raise _database_error()
        return await real(session, older_than)

    monkeypatch.setattr(queries, "prune_fixes", prune)
    return calls


def _fail_save(monkeypatch: pytest.MonkeyPatch, error: Exception, *, after: int = 0) -> None:
    """Make ``save_fixes`` raise ``error`` from its ``after + 1``-th call on."""
    real = queries.save_fixes
    calls = 0

    async def save(session: AsyncSession, fixes: Sequence[LocationFix]) -> int:
        nonlocal calls
        calls += 1
        if calls > after:
            raise error
        return await real(session, fixes)

    monkeypatch.setattr(queries, "save_fixes", save)


async def test_failed_save_is_logged_and_unhealthy_but_not_a_locate_failure(
    sessions: SessionFactory, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _fail_save(monkeypatch, _database_error())
    heartbeat = RecordingHeartbeat()
    env = Env(gateway_with(result(report())), sessions, heartbeat=heartbeat)
    reports = [await env.service.run_cycle() for _ in range(4)]
    assert [(r.located, r.failed, r.healthy) for r in reports] == [(0, 1, False)] * 4
    assert any("fixes failed" in rec.getMessage() and rec.exc_info for rec in caplog.records)
    assert env.notifier.sent == []  # no "Cannot locate"
    assert heartbeat.pings == [False] * 4
    assert await env.fixes() == []


async def test_failed_save_keeps_the_locate_errors_of_other_devices(
    sessions: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fail_save(monkeypatch, _database_error())
    env = Env(_two_device_gateway(), sessions)
    reports = [await env.service.run_cycle() for _ in range(3)]
    # d2 could not be saved; d1's unexpected locate error still counts, and alerts on the third
    assert [(r.located, r.failed, r.healthy) for r in reports] == [(0, 2, False)] * 3
    assert [n.title for n in env.notifier.sent] == ["Cannot locate Phone"]


async def test_database_failure_stores_none_of_the_cycles_fixes(
    sessions: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fail_save(monkeypatch, _database_error(), after=1)  # the second device fails
    gw = FakeGateway(
        devices=[[DEV, Device(id="d2", name="Keys")]],
        locate_results={
            "d1": [result(report())],
            "d2": [
                LocateResult(device_id="d2", requested_at=T0, completed_at=T0, reports=[report()])
            ],
        },
    )
    env = Env(gw, sessions)
    r = await env.service.run_cycle()
    assert (r.located, r.failed, r.healthy, r.new_fixes) == (0, 2, False, 0)
    assert await env.fixes() == []
    async with sessions() as session:
        assert await queries.list_devices(session) == []


async def test_failed_upsert_stores_nothing_and_keeps_other_locate_errors(
    sessions: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def upsert(session: AsyncSession, devices: Sequence[TrackedDevice]) -> None:
        raise _database_error()

    monkeypatch.setattr(queries, "upsert_devices", upsert)
    env = Env(_two_device_gateway(), sessions)
    reports = [await env.service.run_cycle() for _ in range(3)]
    assert [(r.located, r.failed, r.healthy) for r in reports] == [(0, 2, False)] * 3
    assert await env.fixes() == []
    async with sessions() as session:
        assert await queries.list_devices(session) == []
    # d1's unexpected locate error still reached the rules: the third failure alerts
    assert [n.title for n in env.notifier.sent] == ["Cannot locate Phone"]


async def test_unexpected_failure_after_locating_stores_nothing_and_still_notifies(
    sessions: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    gw = FakeGateway(
        health=[make_health(auth=AuthState.MISSING), make_health()],
        devices=[[DEV]],
        locate_results={"d1": [result(report())]},
    )
    env = Env(gw, sessions)
    await env.service.run_cycle()  # AuthRequired
    env.notifier.sent.clear()
    _fail_save(monkeypatch, RuntimeError("bug"))
    with pytest.raises(RuntimeError):
        await env.service.run_cycle()
    assert [n.title for n in env.notifier.sent] == ["Google sign-in restored"]
    assert await env.fixes() == []


async def test_device_not_found_counts_and_next_listing_refreshes(sessions: SessionFactory) -> None:
    gone = GatewayError(ProblemCode.DEVICE_NOT_FOUND)
    gw = gateway_with(gone)
    env = Env(gw, sessions)
    reports = [await env.service.run_cycle() for _ in range(3)]
    assert [r.events for r in reports] == [0, 0, 1]
    assert gw.refresh_flags == [False, True, True]
    assert [n.body for n in env.notifier.sent] == [
        "3 failures in a row, last error: device_not_found"
    ]


async def test_refresh_flag_clears_once_the_device_is_located_again(
    sessions: SessionFactory,
) -> None:
    gone = GatewayError(ProblemCode.DEVICE_NOT_FOUND)
    gw = gateway_with(gone, result(report()), result(report()))
    env = Env(gw, sessions)
    for _ in range(3):
        await env.service.run_cycle()
    assert gw.refresh_flags == [False, True, False]


async def test_refresh_is_kept_when_the_refreshing_listing_fails(sessions: SessionFactory) -> None:
    gone = GatewayError(ProblemCode.DEVICE_NOT_FOUND)
    gw = FakeGateway(
        devices=[[DEV], GatewayUnreachable(), [DEV]],
        locate_results={"d1": [gone]},
    )
    env = Env(gw, sessions)
    for _ in range(3):
        await env.service.run_cycle()
    assert gw.refresh_flags == [False, True, True]


async def test_failed_prune_is_retried_next_cycle(
    sessions: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _record_prunes(monkeypatch, fail_first=1)
    env = Env(gateway_with(result(report())), sessions)
    for _ in range(3):
        await env.service.run_cycle()
    assert len(calls) == 2
