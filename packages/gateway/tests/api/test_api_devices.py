from datetime import UTC, datetime

from findhub_contract import AuthState, DeviceList, Health, ProblemCode
from httpx import ASGITransport, AsyncClient

from findhub_gateway.api.app import create_app
from findhub_gateway.app.settings import GatewaySettings
from findhub_gateway.app.wiring import assemble_services
from findhub_gateway.errors import ProblemError

from ..fakes import FakeGoogle


async def test_devices_cached_and_refresh(client: AsyncClient, fake: FakeGoogle) -> None:
    r = await client.get("/v1/devices")
    assert DeviceList.model_validate(r.json()).devices[0].id == "d1"
    await client.get("/v1/devices")
    assert fake.list_calls == 1
    await client.get("/v1/devices", params={"refresh": "true"})
    assert fake.list_calls == 2


async def test_bad_refresh_is_422_problem(client: AsyncClient) -> None:
    r = await client.get("/v1/devices", params={"refresh": "maybe"})
    assert r.status_code == 422
    assert r.headers["content-type"] == "application/problem+json"
    assert r.json()["code"] == "invalid_request"
    assert r.json()["status"] == 422


async def test_revoked_auth_503_without_backend_call(client: AsyncClient, fake: FakeGoogle) -> None:
    fake.state = AuthState.REVOKED
    r = await client.get("/v1/devices")
    assert r.status_code == 503
    assert r.json()["code"] == "auth_required"
    assert fake.list_calls == 0


async def test_backend_problem_passes_through(client: AsyncClient, fake: FakeGoogle) -> None:
    fake.devices_error = ProblemError(ProblemCode.UPSTREAM_ERROR, "boom")
    r = await client.get("/v1/devices")
    assert r.status_code == 502
    assert r.json()["detail"] == "boom"


async def test_unexpected_exception_is_500_problem(fake: FakeGoogle) -> None:
    async def explode() -> list[object]:
        raise RuntimeError("secret internals")

    fake.list_devices = explode  # type: ignore[method-assign,assignment]
    app = create_app(assemble_services(fake, GatewaySettings()), token=None)
    async with AsyncClient(
        transport=ASGITransport(app, raise_app_exceptions=False), base_url="http://gw"
    ) as c:
        r = await c.get("/v1/devices")
    assert r.status_code == 500
    assert r.json()["code"] == "internal_error"
    assert "secret internals" not in r.text


async def test_health_ok_and_down(client: AsyncClient, fake: FakeGoogle) -> None:
    r = await client.get("/v1/health")
    assert r.status_code == 200
    h = Health.model_validate(r.json())
    assert h.status == "ok"
    assert h.push.connected
    assert h.push.last_message_at is not None
    assert h.push.last_message_at <= datetime.now(UTC)
    fake.state = AuthState.REVOKED
    r = await client.get("/v1/health")
    assert r.status_code == 503
    assert r.json()["status"] == "down"
    assert r.json()["push"]["connected"] is False


async def test_lifespan_starts_and_stops(settings: GatewaySettings, fake: FakeGoogle) -> None:
    app = create_app(assemble_services(fake, settings), token=None)
    async with app.router.lifespan_context(app):
        assert fake.start_calls == 1
    assert fake.stop_calls == 1
