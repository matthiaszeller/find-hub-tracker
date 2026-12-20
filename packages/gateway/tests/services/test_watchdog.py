import asyncio
from datetime import UTC, datetime

from findhub_contract import HealthStatus

from findhub_gateway.app.settings import GatewaySettings
from findhub_gateway.app.wiring import watchdog_timings
from findhub_gateway.services import PushWatchdog

from ..fakes import FakePushChannel


class Rig:
    def __init__(self, **overrides: float) -> None:
        overrides.setdefault("push_startup_grace_s", 0)
        self.t = 1000.0
        self.channel: FakePushChannel | None = FakePushChannel()
        self.gave_up = 0
        self.dog = PushWatchdog(
            lambda: self.channel,
            watchdog_timings(GatewaySettings(gateway_backend="fake", **overrides)),
            on_give_up=self._give_up,
            mono=lambda: self.t,
            wall=lambda: datetime(2026, 1, 1, tzinfo=UTC),
        )

    def _give_up(self) -> None:
        self.gave_up += 1

    async def at(self, dt: float) -> None:
        self.t += dt
        await self.dog.check_once()


async def test_healthy_is_ok() -> None:
    r = Rig()
    await r.dog.check_once()
    assert r.dog.is_ready()
    assert r.dog.status() is HealthStatus.OK
    ph = r.dog.push_health()
    assert ph.connected and ph.last_message_at == datetime(2025, 12, 31, 23, 59, 59, tzinfo=UTC)


async def test_before_first_check_is_degraded() -> None:
    r = Rig()
    assert not r.dog.is_ready()
    assert r.dog.status() is HealthStatus.DEGRADED


async def test_nudge_then_restart_then_give_up_once() -> None:
    r = Rig()
    assert r.channel
    r.channel.healthy = False
    await r.at(0)
    assert (r.channel.nudges, r.channel.restarts) == (0, 0)
    await r.at(60)
    assert (r.channel.nudges, r.channel.restarts) == (1, 0)
    await r.at(60)  # 120
    assert r.channel.nudges == 2
    await r.at(60)  # 180
    assert r.channel.restarts == 1
    assert r.dog.push_health().restarts == 1
    await r.at(15)  # backoff 30 s not elapsed
    assert r.channel.restarts == 1
    await r.at(15)  # 210: second restart, backoff now 60
    assert r.channel.restarts == 2
    await r.at(45)
    assert r.channel.restarts == 2
    await r.at(15)
    assert r.channel.restarts == 3
    assert r.gave_up == 0
    await r.at(900)
    assert r.gave_up == 1
    assert r.dog.status() is HealthStatus.DOWN
    await r.at(15)
    assert r.gave_up == 1


async def test_backoff_caps() -> None:
    r = Rig(push_exit_after_s=1e9)
    assert r.channel
    r.channel.healthy = False
    r.channel.supervisor_running = False
    gaps = []
    last = None
    for _ in range(500):
        before = r.channel.restarts
        await r.at(10)
        if r.channel.restarts > before:
            gaps.append(None if last is None else r.t - last)
            last = r.t
        if r.gave_up:
            break
    assert gaps[1:6] == [30, 60, 120, 240, 480]
    assert max(g for g in gaps if g) == 600


async def test_supervisor_blip_waits_one_check_before_restarting() -> None:
    r = Rig()
    assert r.channel
    r.channel.healthy = False
    r.channel.supervisor_running = False
    await r.at(0)  # the supervisor is reconnecting by itself
    assert r.channel.restarts == 0
    r.channel.supervisor_running = True
    await r.at(15)
    r.channel.supervisor_running = False
    await r.at(15)  # a new blip, not two in a row
    assert r.channel.restarts == 0
    await r.at(15)  # still down on the next check
    assert r.channel.restarts == 1


async def test_supervisor_death_restarts_and_recovery_resets() -> None:
    r = Rig()
    assert r.channel
    r.channel.healthy = False
    r.channel.supervisor_running = False
    await r.at(0)
    await r.at(15)
    assert r.channel.restarts == 1
    r.channel.healthy = True
    r.channel.supervisor_running = True
    await r.at(5)
    assert r.dog.status() is HealthStatus.OK
    r.channel.healthy = False
    await r.at(100)
    assert r.channel.nudges == 0  # new episode clock
    await r.at(60)
    assert r.channel.nudges == 1
    r.channel.healthy = True
    r.channel.supervisor_running = True
    await r.at(1)
    r.channel.healthy = False
    r.channel.supervisor_running = False
    await r.at(1)
    await r.at(1)
    assert r.channel.restarts == 2  # backoff was reset


async def test_failing_restart_is_survived() -> None:
    r = Rig()
    assert r.channel

    async def boom() -> None:
        raise RuntimeError("x")

    r.channel.restart = boom  # type: ignore[method-assign]
    r.channel.healthy = False
    r.channel.supervisor_running = False
    await r.at(0)
    await r.at(15)
    assert r.dog.push_health().restarts == 1


async def test_no_channel() -> None:
    r = Rig()
    r.channel = None
    await r.dog.check_once()
    assert not r.dog.is_ready()
    assert not r.dog.push_health().connected


async def test_report_failure_wakes_run() -> None:
    r = Rig(push_check_interval_s=3600)
    task = asyncio.create_task(r.dog.run())
    await asyncio.sleep(0.01)
    assert r.channel
    r.channel.healthy = False
    assert r.dog.is_ready()
    r.dog.report_failure()
    await asyncio.sleep(0.01)
    assert not r.dog.is_ready()
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def test_startup_grace_defers_restart() -> None:
    r = Rig(push_startup_grace_s=60)
    assert r.channel
    r.channel.healthy = False
    r.channel.supervisor_running = False
    await r.at(0)
    await r.at(30)
    assert r.channel.restarts == 0
    assert r.dog.status() is HealthStatus.DEGRADED
    await r.at(29)  # 59 s
    assert r.channel.restarts == 0
    await r.at(1)  # 60 s: grace over; the supervisor has been down for several checks
    assert r.channel.restarts == 1


async def test_no_grace_after_healthy_seen() -> None:
    r = Rig(push_startup_grace_s=60)
    assert r.channel
    await r.at(0)
    r.channel.healthy = False
    r.channel.supervisor_running = False
    await r.at(1)
    assert r.channel.restarts == 0  # one blip
    await r.at(1)
    assert r.channel.restarts == 1


async def test_restart_gives_the_new_receiver_one_check_of_allowance() -> None:
    r = Rig()
    assert r.channel
    r.channel.healthy = False
    r.channel.supervisor_running = False
    await r.at(0)
    await r.at(15)
    assert r.channel.restarts == 1
    await r.at(30)  # backoff over; the restarted supervisor is not up yet: one blip
    assert r.channel.restarts == 1
    await r.at(15)
    assert r.channel.restarts == 2
