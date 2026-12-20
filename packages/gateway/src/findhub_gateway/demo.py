"""Demo backend served when ``GATEWAY_BACKEND=fake``: two devices that random-walk."""

import random
from collections.abc import Callable
from datetime import datetime, timedelta

from findhub_contract import AuthState, Device, LocationReport, ReportSource, ReportStatus

from findhub_gateway.services import PushChannel, PushSnapshot

_START: dict[str, tuple[float, float]] = {
    "demo-1": (48.1371, 11.5761),
    "demo-2": (48.1351, 11.5820),
}


class _AlwaysHealthyPush:
    """A push channel that is always up, so the demo gateway reports ``ok``."""

    def snapshot(self) -> PushSnapshot:
        return PushSnapshot(healthy=True, supervisor_running=True, seconds_since_activity=1.0)

    def nudge(self) -> None:
        pass

    async def restart(self) -> None:
        pass


class DemoBackend:
    """Two devices whose locations random-walk around Munich on each locate."""

    def __init__(self, *, now: Callable[[], datetime], rng: random.Random) -> None:
        self._now = now
        self._rng = rng
        self._devices = [
            Device(id="demo-1", name="Keys", type="keys"),
            Device(id="demo-2", name="Bag"),
        ]
        self._walk = dict(_START)
        self._channel = _AlwaysHealthyPush()

    def auth_state(self) -> AuthState:
        return AuthState.OK

    def push_channel(self) -> PushChannel | None:
        return self._channel

    async def start(self) -> None:
        pass

    async def stop(self) -> None:
        pass

    async def list_devices(self) -> list[Device]:
        return list(self._devices)

    async def locate(self, device_id: str, name: str) -> list[LocationReport]:
        if device_id not in self._walk:
            return []
        lat, lon = self._walk[device_id]
        lat += self._rng.uniform(-0.0005, 0.0005)
        lon += self._rng.uniform(-0.0005, 0.0005)
        self._walk[device_id] = (lat, lon)
        return [
            LocationReport(
                observed_at=self._now() - timedelta(seconds=30),
                latitude=lat,
                longitude=lon,
                accuracy_m=20.0,
                source=ReportSource.NETWORK,
                status=ReportStatus.CROWDSOURCED,
            )
        ]
