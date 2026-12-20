from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient

from findhub_gateway.api.app import create_app
from findhub_gateway.app.settings import GatewaySettings
from findhub_gateway.app.wiring import assemble_services

from ..fakes import FakeGoogle


@pytest.fixture
async def secured(fake: FakeGoogle) -> AsyncIterator[AsyncClient]:
    app = create_app(assemble_services(fake, GatewaySettings()), token="s3cret")
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app), base_url="http://gw") as c,
    ):
        yield c


async def test_missing_token_401(secured: AsyncClient) -> None:
    r = await secured.get("/v1/devices")
    assert r.status_code == 401
    assert r.headers["content-type"] == "application/problem+json"
    assert r.json()["code"] == "unauthorized"


async def test_wrong_token_401(secured: AsyncClient) -> None:
    r = await secured.get("/v1/devices", headers={"Authorization": "Bearer nope"})
    assert r.status_code == 401


async def test_right_token_200(secured: AsyncClient) -> None:
    r = await secured.get("/v1/devices", headers={"Authorization": "Bearer s3cret"})
    assert r.status_code == 200


async def test_health_and_openapi_public(secured: AsyncClient) -> None:
    assert (await secured.get("/v1/health")).status_code == 200
    assert (await secured.get("/openapi.json")).status_code == 200


async def test_no_token_configured_is_open(client: AsyncClient) -> None:
    assert (await client.get("/v1/devices")).status_code == 200
