"""Scriptable in-memory backend and push channel for tests."""

import asyncio

from findhub_contract import AuthState, Device, LocationReport

from findhub_gateway.errors import ProblemError
from findhub_gateway.services import PushChannel, PushSnapshot


class FakePushChannel:
    """A push channel whose state tests set directly."""

    def __init__(self) -> None:
        self.healthy = True
        self.supervisor_running = True
        self.seconds_since_activity: float | None = 1.0
        self.nudges = 0
        self.restarts = 0

    def snapshot(self) -> PushSnapshot:
        return PushSnapshot(self.healthy, self.supervisor_running, self.seconds_since_activity)

    def nudge(self) -> None:
        self.nudges += 1

    async def restart(self) -> None:
        self.restarts += 1


class FakeGoogle:
    """Fake ``Backend``: scripted devices, reports, delays and errors, with call counters."""

    def __init__(self, devices: list[Device] | None = None) -> None:
        self.devices: list[Device] = list(devices or [])
        self.reports: dict[str, list[LocationReport]] = {}
        self.delay_s: dict[str, float] = {}
        self.error: dict[str, ProblemError] = {}
        self.devices_error: ProblemError | None = None
        self.devices_delay_s = 0.0
        self.state = AuthState.OK
        self.channel = FakePushChannel()
        self.start_calls = 0
        self.stop_calls = 0
        self.list_calls = 0
        self.locate_calls: dict[str, int] = {}

    def auth_state(self) -> AuthState:
        return self.state

    def push_channel(self) -> PushChannel | None:
        return self.channel if self.state is AuthState.OK else None

    async def start(self) -> None:
        self.start_calls += 1

    async def stop(self) -> None:
        self.stop_calls += 1

    async def list_devices(self) -> list[Device]:
        self.list_calls += 1
        if self.devices_delay_s:
            await asyncio.sleep(self.devices_delay_s)
        if self.devices_error is not None:
            raise self.devices_error
        return list(self.devices)

    async def locate(self, device_id: str, name: str) -> list[LocationReport]:
        self.locate_calls[device_id] = self.locate_calls.get(device_id, 0) + 1
        if (delay := self.delay_s.get(device_id)) is not None:
            await asyncio.sleep(delay)
        if (err := self.error.get(device_id)) is not None:
            raise err
        if device_id in self.reports:
            return list(self.reports[device_id])
        return []
