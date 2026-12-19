"""Scriptable in-memory backend for tests and ``GATEWAY_BACKEND=fake``."""

import asyncio
import random
from datetime import UTC, datetime, timedelta
from typing import Self

from findhub_contract import AuthState, Device, LocationReport, ReportSource, ReportStatus

from findhub_gateway.errors import GatewayError
from findhub_gateway.push import PushChannel, PushSnapshot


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
        self.error: dict[str, GatewayError] = {}
        self.devices_error: GatewayError | None = None
        self.devices_delay_s = 0.0
        self.state = AuthState.OK
        self.channel = FakePushChannel()
        self.start_calls = 0
        self.stop_calls = 0
        self.list_calls = 0
        self.locate_calls: dict[str, int] = {}

    @classmethod
    def demo(cls) -> Self:
        """Two devices whose locations random-walk around Munich on each locate."""
        fake = cls([Device(id="demo-1", name="Keys", type="keys"), Device(id="demo-2", name="Bag")])
        fake._walk = {"demo-1": (48.1371, 11.5761), "demo-2": (48.1351, 11.5820)}
        return fake

    _walk: dict[str, tuple[float, float]] | None = None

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
        if self._walk is not None and device_id in self._walk:
            lat, lon = self._walk[device_id]
            lat += random.uniform(-0.0005, 0.0005)
            lon += random.uniform(-0.0005, 0.0005)
            self._walk[device_id] = (lat, lon)
            return [
                LocationReport(
                    observed_at=datetime.now(UTC) - timedelta(seconds=30),
                    latitude=lat,
                    longitude=lon,
                    accuracy_m=20.0,
                    source=ReportSource.NETWORK,
                    status=ReportStatus.CROWDSOURCED,
                )
            ]
        return []
