"""Scheduler tests: fixed rate, early probing after a skipped cycle, the outermost handler."""

import asyncio
import logging
from typing import Any

import pytest
from findhub_contract import GatewayUnreachable, Health, HealthStatus

from findhub_tracker.persistence.database import SessionFactory

from ..fakes import (
    DEV,
    Env,
    FakeGateway,
    gateway_with,
    make_health,
    report,
    result,
)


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


async def test_run_forever_cycles_and_stops_promptly(sessions: SessionFactory) -> None:
    gw = TwoCycles(devices=[[DEV]], locate_results={"d1": [result(report())]})
    second_cycle = gw.second
    env = Env(gw, sessions)
    stop = asyncio.Event()
    task = asyncio.create_task(env.scheduler.run_forever(stop))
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
    task = asyncio.create_task(env.scheduler.run_forever(stop))
    async with asyncio.timeout(1):
        await second_cycle.wait()
    stop.set()
    async with asyncio.timeout(1):
        await task


async def test_run_forever_does_not_swallow_cancellation(sessions: SessionFactory) -> None:
    env = Env(gateway_with(result(report())), sessions)
    task = asyncio.create_task(env.scheduler.run_forever(asyncio.Event()))
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def _until(predicate: Any) -> None:
    async with asyncio.timeout(1):
        while not predicate():  # noqa: ASYNC110
            await asyncio.sleep(0.005)


def _degraded() -> Health:
    return make_health(HealthStatus.DEGRADED)


async def test_probe_triggers_early_cycle(
    caplog: pytest.LogCaptureFixture, sessions: SessionFactory
) -> None:
    caplog.set_level(logging.INFO, logger="findhub_tracker.services.cycle_report")
    gw = gateway_with(result(report()), health=[_degraded(), _degraded(), make_health()])
    env = Env(gw, sessions, poll_interval_s=30, retry_interval_s=0.01)
    stop = asyncio.Event()
    task = asyncio.create_task(env.scheduler.run_forever(stop))
    await _until(lambda: gw.locate_calls.get("d1", 0) == 1)
    stop.set()
    async with asyncio.timeout(1):
        await task
    assert gw.health_calls == 4  # cycle, two probes (one degraded), then the early cycle
    messages = [
        r.getMessage() for r in caplog.records if r.name == "findhub_tracker.services.cycle_report"
    ]
    assert "cycle skipped: gateway degraded" in messages
    assert "cycle (early, gateway recovered): located=1 failed=0 new_fixes=1 events=0" in messages


async def test_probes_do_not_feed_rules(sessions: SessionFactory) -> None:
    gw = gateway_with(result(report()), health=[_degraded()])
    env = Env(gw, sessions, poll_interval_s=30, retry_interval_s=0.005)
    stop = asyncio.Event()
    task = asyncio.create_task(env.scheduler.run_forever(stop))
    await _until(lambda: gw.health_calls >= 8)
    stop.set()
    async with asyncio.timeout(1):
        await task
    assert env.notifier.sent == []  # one regular cycle only; probes are not unhealthy cycles


async def test_down_gateway_alerts_after_regular_cycles(sessions: SessionFactory) -> None:
    gw = gateway_with(result(report()), health=[GatewayUnreachable()])
    env = Env(gw, sessions, poll_interval_s=0.05, retry_interval_s=0.005)
    stop = asyncio.Event()
    task = asyncio.create_task(env.scheduler.run_forever(stop))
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
    task = asyncio.create_task(env.scheduler.run_forever(stop))
    await asyncio.sleep(0.12)
    stop.set()
    async with asyncio.timeout(1):
        await task
    assert gw.health_calls <= 3  # only regular cycles


async def test_stop_during_probing_is_prompt(sessions: SessionFactory) -> None:
    gw = gateway_with(result(report()), health=[_degraded()])
    env = Env(gw, sessions, poll_interval_s=30, retry_interval_s=0.01)
    stop = asyncio.Event()
    task = asyncio.create_task(env.scheduler.run_forever(stop))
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
        health=[_degraded(), GatewayUnreachable(), make_health()],
    )
    env = Env(gw, sessions, poll_interval_s=30, retry_interval_s=0.005)
    stop = asyncio.Event()
    task = asyncio.create_task(env.scheduler.run_forever(stop))
    await _until(lambda: gw.locate_calls.get("d1", 0) == 1)
    stop.set()
    async with asyncio.timeout(1):
        await task
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


async def test_unexpected_probe_error_reaches_the_outermost_handler(
    caplog: pytest.LogCaptureFixture, sessions: SessionFactory
) -> None:
    gw = gateway_with(result(report()), health=[_degraded(), RuntimeError("x")])
    env = Env(gw, sessions, poll_interval_s=30, retry_interval_s=0.005)
    stop = asyncio.Event()
    task = asyncio.create_task(env.scheduler.run_forever(stop))
    await _until(lambda: any(r.exc_info for r in caplog.records))
    stop.set()
    async with asyncio.timeout(1):
        await task
    assert [r.getMessage() for r in caplog.records if r.exc_info] == ["cycle failed"]
