from findhub_contract import AuthState
from httpx import ASGITransport, AsyncClient

from findhub_gateway.api.app import create_app
from findhub_gateway.app.settings import GatewaySettings
from findhub_gateway.app.wiring import assemble_services

from ..fakes import FakeGoogle


async def test_ok_shape(client: AsyncClient) -> None:
    r = await client.get("/v1/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["auth"] == {"state": "ok"}
    assert body["push"]["connected"] is True
    assert body["push"]["restarts"] == 0
    assert body["push"]["last_message_at"].endswith("Z")


async def test_degraded_is_503(fake: FakeGoogle) -> None:
    import asyncio

    settings = GatewaySettings(gateway_backend="fake", push_check_interval_s=0.01)
    app = create_app(assemble_services(fake, settings), token=None)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app), base_url="http://gw") as c,
    ):
        assert (await c.get("/v1/health")).status_code == 200
        fake.channel.healthy = False
        await asyncio.sleep(0.1)
        r = await c.get("/v1/health")
        assert r.status_code == 503
        assert r.json()["status"] == "degraded"
        assert r.json()["push"]["connected"] is False


async def test_auth_missing_is_down(client: AsyncClient, fake: FakeGoogle) -> None:
    fake.state = AuthState.MISSING
    r = await client.get("/v1/health")
    assert r.status_code == 503
    assert r.json()["status"] == "down"
    assert r.json()["auth"]["state"] == "missing"
