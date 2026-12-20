"""Shared test doubles: scripted gateway, recording notifier, fixed clock."""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

import httpx
from findhub_contract import (
    PROBLEM_STATUS,
    PROBLEM_TYPE_BASE,
    AuthHealth,
    AuthState,
    Device,
    DeviceList,
    GatewayClient,
    GatewayError,
    GatewayUnreachable,
    Health,
    HealthStatus,
    LocateResult,
    Problem,
    PushHealth,
)

from findhub_tracker.adapters.heartbeat import Heartbeat
from findhub_tracker.domain.models import DeviceInfo, LocationFix
from findhub_tracker.domain.notifications import Notification
from findhub_tracker.persistence.database import make_engine
from findhub_tracker.persistence.store import Store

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


def _next[T](script: Scripted[T], index: int) -> T | Exception:
    return script[min(index, len(script) - 1)]


class FakeGateway:
    """A scripted gateway: an ``httpx.MockTransport`` handler that speaks the HTTP contract.

    Each script is a list indexed by the call number (cycle); the last entry repeats.
    ``locate_results`` maps a device id to its script. A script entry is a body (``Health``,
    device list, ``LocateResult``) or an exception: a ``GatewayUnreachable`` becomes a
    connection error, any other ``GatewayError`` a problem response with that code, and
    anything else is raised out of the transport as it is.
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
        self.refresh_flags: list[bool] = []
        self.locate_calls: dict[str, int] = {}

    def client(self) -> GatewayClient:
        """A real ``GatewayClient`` whose requests are answered by this fake."""
        http = httpx.AsyncClient(transport=httpx.MockTransport(self), base_url="http://gw/v1/")
        return GatewayClient(http)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/v1/")
        if path == "health":
            return self._respond(self.next_health())
        if path == "devices":
            refresh = request.url.params.get("refresh") == "true"
            return self._respond(self._next_devices(refresh=refresh))
        device_id = path.removeprefix("devices/").removesuffix("/locate")
        return self._respond(self._next_locate(device_id))

    def next_health(self) -> Health | Exception:
        """The scripted answer to the next ``GET /health``."""
        i = self.health_calls
        self.health_calls += 1
        return _next(self._health, i)

    def _next_devices(self, *, refresh: bool) -> list[Device] | Exception:
        self.refresh_flags.append(refresh)
        i = self.devices_calls
        self.devices_calls += 1
        return _next(self._devices, i)

    def _next_locate(self, device_id: str) -> LocateResult | Exception:
        i = self.locate_calls.get(device_id, 0)
        self.locate_calls[device_id] = i + 1
        return _next(self._locate[device_id], i)

    @staticmethod
    def _respond(item: object) -> httpx.Response:
        match item:
            case GatewayUnreachable():
                raise httpx.ConnectError("scripted: gateway unreachable")
            case GatewayError(code=code):
                status = next((st for c, st in PROBLEM_STATUS.items() if c == code), 500)
                body = Problem(
                    type=PROBLEM_TYPE_BASE + code, title=code, status=status, code=code
                ).model_dump(mode="json")
                return httpx.Response(status, json=body)
            case Exception():
                raise item
            case Health():
                return httpx.Response(200, json=item.model_dump(mode="json"))
            case LocateResult():
                return httpx.Response(200, json=item.model_dump(mode="json"))
            case list():
                return httpx.Response(200, json=DeviceList(devices=item).model_dump(mode="json"))
        raise AssertionError(f"unscriptable item: {item!r}")


class RecordingNotifier:
    """A ``Notifier`` that records what it was sent."""

    def __init__(self, *, fail: bool = False) -> None:
        self.sent: list[Notification] = []
        self.fail = fail

    async def send(self, n: Notification) -> None:
        self.sent.append(n)
        if self.fail:
            raise RuntimeError("notifier failed")


class FailingStore(Store):
    """An in-memory ``Store`` whose chosen operations raise ``RuntimeError``.

    ``fail_prunes`` makes only the first N prunes fail.
    """

    def __init__(
        self, *, fail_save: bool = False, fail_upsert: bool = False, fail_prunes: int = 0
    ) -> None:
        super().__init__(make_engine("sqlite://"))
        self.fail_save = fail_save
        self.fail_upsert = fail_upsert
        self.fail_prunes = fail_prunes
        self.prune_calls = 0

    def save_fixes(self, fixes: Sequence[LocationFix]) -> int:
        if self.fail_save:
            raise RuntimeError("save failed")
        return super().save_fixes(fixes)

    def upsert_devices(self, devices: Sequence[DeviceInfo]) -> None:
        if self.fail_upsert:
            raise RuntimeError("upsert failed")
        super().upsert_devices(devices)

    def prune(self, older_than: datetime) -> int:
        self.prune_calls += 1
        if self.prune_calls <= self.fail_prunes:
            raise RuntimeError("prune failed")
        return super().prune(older_than)


class RecordingHeartbeat(Heartbeat):
    """A ``Heartbeat`` that records ``ok`` instead of calling out."""

    def __init__(self) -> None:
        super().__init__("http://heartbeat.invalid", httpx.AsyncClient())
        self.pings: list[bool] = []

    async def ping(self, *, ok: bool) -> None:
        self.pings.append(ok)
