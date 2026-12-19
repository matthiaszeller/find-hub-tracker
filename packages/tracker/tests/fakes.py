"""Shared test doubles: scripted source, recording notifier, fixed clock."""

from datetime import UTC, datetime, timedelta

from findhub_contract import (
    AuthHealth,
    AuthState,
    Device,
    Health,
    HealthStatus,
    LocateResult,
    PushHealth,
)

from findhub_tracker.notify import Notification

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


class FixedClock:
    """A callable clock that only moves when told to."""

    def __init__(self, start: datetime = T0) -> None:
        self.current = start

    def __call__(self) -> datetime:
        return self.current

    def advance(self, **kwargs: float) -> datetime:

        self.current += timedelta(**kwargs)
        return self.current


def make_health(status: HealthStatus = HealthStatus.OK, auth: AuthState = AuthState.OK) -> Health:
    """Build a ``Health`` body."""
    return Health(
        status=status,
        version="test",
        auth=AuthHealth(state=auth),
        push=PushHealth(connected=True),
    )


type Scripted[T] = list[T | Exception]


def _next[T](script: Scripted[T], index: int) -> T:
    item = script[min(index, len(script) - 1)]
    if isinstance(item, Exception):
        raise item
    return item


class FakeSource:
    """A ``LocationSource`` scripted per cycle.

    Each script is a list indexed by the call number (cycle); the last entry repeats.
    An entry that is an exception is raised. ``locate_results`` maps a device id to its script.
    """

    def __init__(
        self,
        *,
        health: Scripted[Health] | None = None,
        devices: Scripted[list[Device]] | None = None,
        locate_results: dict[str, Scripted[LocateResult]] | None = None,
    ) -> None:
        self._health = health or [make_health()]
        self._devices = devices or [[]]
        self._locate = locate_results or {}
        self.health_calls = 0
        self.devices_calls = 0
        self.locate_calls: dict[str, int] = {}

    async def health(self) -> Health:
        i = self.health_calls
        self.health_calls += 1
        return _next(self._health, i)

    async def devices(self) -> list[Device]:
        i = self.devices_calls
        self.devices_calls += 1
        return _next(self._devices, i)

    async def locate(self, device_id: str) -> LocateResult:
        i = self.locate_calls.get(device_id, 0)
        self.locate_calls[device_id] = i + 1
        return _next(self._locate[device_id], i)


class RecordingNotifier:
    """A ``Notifier`` that records what it was sent."""

    def __init__(self, *, fail: bool = False) -> None:
        self.sent: list[Notification] = []
        self.fail = fail

    async def send(self, n: Notification) -> None:
        self.sent.append(n)
        if self.fail:
            raise RuntimeError("notifier failed")
