from datetime import UTC, datetime

from findhub_contract import (
    AuthState,
    LocateResult,
    LocationReport,
    ProblemCode,
    ReportSource,
    ReportStatus,
)
from httpx import ASGITransport, AsyncClient

from findhub_gateway.api.app import create_app
from findhub_gateway.app.settings import GatewaySettings
from findhub_gateway.app.wiring import assemble_services
from findhub_gateway.errors import ProblemError

from ..fakes import FakeGoogle


async def test_locate_ok_default_body(client: AsyncClient, fake: FakeGoogle) -> None:
    fake.reports["d1"] = [
        LocationReport(
            observed_at=datetime(2026, 1, 1, tzinfo=UTC),
            latitude=1.0,
            longitude=2.0,
            source=ReportSource.OWN,
            status=ReportStatus.LAST_KNOWN,
        )
    ]
    r = await client.post("/v1/devices/d1/locate")
    assert r.status_code == 200
    result = LocateResult.model_validate(r.json())
    assert result.device_id == "d1"
    assert len(result.reports) == 1
    assert result.completed_at >= result.requested_at


async def test_locate_empty_reports_is_200(client: AsyncClient) -> None:
    r = await client.post("/v1/devices/d1/locate", json={"timeout_s": 10})
    assert r.status_code == 200
    assert r.json()["reports"] == []


async def test_locate_bad_timeout_422(client: AsyncClient) -> None:
    r = await client.post("/v1/devices/d1/locate", json={"timeout_s": 1})
    assert r.status_code == 422
    assert r.json()["code"] == "invalid_request"


async def test_locate_unknown_device_404(client: AsyncClient) -> None:
    r = await client.post("/v1/devices/zzz/locate")
    assert r.status_code == 404
    assert r.json()["code"] == "device_not_found"


async def test_locate_push_down_503(settings: GatewaySettings, fake: FakeGoogle) -> None:
    fake.channel.healthy = False  # the watchdog's first check (at startup) sees this
    app = create_app(assemble_services(fake, settings), token=None)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app), base_url="http://gw") as c,
    ):
        r = await c.post("/v1/devices/d1/locate")
    assert r.status_code == 503
    assert r.json()["code"] == "push_unavailable"


async def test_locate_auth_503(client: AsyncClient, fake: FakeGoogle) -> None:
    fake.state = AuthState.REVOKED
    r = await client.post("/v1/devices/d1/locate")
    assert r.status_code == 503
    assert r.json()["code"] == "auth_required"


async def test_locate_backend_problem(client: AsyncClient, fake: FakeGoogle) -> None:
    fake.error["d1"] = ProblemError(ProblemCode.UPSTREAM_ERROR, "boom")
    r = await client.post("/v1/devices/d1/locate")
    assert r.status_code == 502
    assert r.json()["detail"] == "boom"
