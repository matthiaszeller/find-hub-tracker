"""Shared test doubles: scripted gateway, recording notifier, fixed clock."""

from dataclasses import KW_ONLY, dataclass, field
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
    LocationReport,
    Problem,
    PushHealth,
    ReportSource,
    ReportStatus,
)
from sqlalchemy.exc import OperationalError

from findhub_tracker.adapters.heartbeat import Heartbeat
from findhub_tracker.app.settings import TrackerSettings
from findhub_tracker.domain.health import HealthRules
from findhub_tracker.domain.models import LocationFix
from findhub_tracker.domain.notifications import Notification
from findhub_tracker.errors import NotificationFailed
from findhub_tracker.persistence import queries
from findhub_tracker.persistence.database import SessionFactory
from findhub_tracker.services.poll_cycle import PollCycle
from findhub_tracker.services.retention import Retention
from findhub_tracker.services.scheduler import Scheduler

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
            raise NotificationFailed("notifier failed")


def recording_heartbeat() -> tuple[Heartbeat, list[str]]:
    """A real ``Heartbeat`` over a mock transport, and the URLs it pinged."""
    urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        urls.append(str(request.url))
        return httpx.Response(200)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return Heartbeat("http://heartbeat.invalid", client), urls


DEV = Device(id="d1", name="Phone")


def report(minutes: int = 0, lat: float = 50.0) -> LocationReport:
    """A location report ``minutes`` after ``T0``."""
    return LocationReport(
        observed_at=T0 + timedelta(minutes=minutes),
        latitude=lat,
        longitude=8.0,
        accuracy_m=5.0,
        source=ReportSource.OWN,
        status=ReportStatus.LAST_KNOWN,
    )


def result(*reports: LocationReport) -> LocateResult:
    """A locate answer for ``DEV``."""
    return LocateResult(device_id="d1", requested_at=T0, completed_at=T0, reports=list(reports))


def gateway_with(*scripted: LocateResult | Exception, **kw: object) -> FakeGateway:
    """A gateway listing ``DEV`` once, whose locates answer with ``scripted`` in turn."""
    return FakeGateway(devices=[[DEV]], locate_results={"d1": list(scripted)}, **kw)  # type: ignore[arg-type]


def database_error() -> OperationalError:
    """What SQLAlchemy raises when the database fails."""
    return OperationalError("INSERT", {}, Exception("disk I/O error"))


@dataclass
class Env:
    """A poll cycle and scheduler on a fake gateway, a recording notifier and a fixed clock."""

    gateway: FakeGateway
    sessions: SessionFactory
    _: KW_ONLY
    notifier: RecordingNotifier = field(default_factory=RecordingNotifier)
    heartbeat: Heartbeat | None = None
    poll_interval_s: float = 0.05
    retry_interval_s: float = 30
    clock: FixedClock = field(default_factory=FixedClock)
    cycle: PollCycle = field(init=False)
    scheduler: Scheduler = field(init=False)

    def __post_init__(self) -> None:
        settings = TrackerSettings(_env_file=None)
        client = self.gateway.client()
        self.cycle = PollCycle(
            client=client,
            sessions=self.sessions,
            notifier=self.notifier,
            heartbeat=self.heartbeat,
            rules=HealthRules(
                locate_fail_threshold=settings.locate_fail_threshold,
                gateway_down_after_cycles=settings.gateway_down_after_cycles,
            ),
            retention=Retention(self.sessions, settings.retention_days),
            locate_concurrency=settings.locate_concurrency,
            move_threshold_m=settings.move_threshold_m,
            now=self.clock,
        )
        self.scheduler = Scheduler(
            cycle=self.cycle,
            client=client,
            heartbeat=self.heartbeat,
            poll_interval_s=self.poll_interval_s,
            retry_interval_s=self.retry_interval_s,
        )

    async def fixes(self, device_id: str | None = None) -> list[LocationFix]:
        """The stored fixes."""
        async with self.sessions() as session:
            return await queries.list_fixes(session, device_id)

    def titles(self) -> list[str]:
        """Titles of the notifications sent so far."""
        return [n.title for n in self.notifier.sent]
