"""A backend whose start raises or hangs does not stop the app; push stays unhealthy."""

import asyncio

import pytest
from findhub_contract import Device
from httpx import ASGITransport, AsyncClient

from findhub_gateway.api.app import create_app
from findhub_gateway.app.settings import GatewaySettings
from findhub_gateway.app.wiring import assemble_services

from ..fakes import FakeGoogle


class RaisingStart(FakeGoogle):
    async def start(self) -> None:
        raise RuntimeError("fork failed to load")


class HangingStart(FakeGoogle):
    async def start(self) -> None:
        await asyncio.Event().wait()


@pytest.mark.parametrize("backend_type", [RaisingStart, HangingStart])
async def test_failed_start_leaves_app_up_and_degraded(
    backend_type: type[FakeGoogle], settings: GatewaySettings
) -> None:
    backend = backend_type([Device(id="d1", name="Keys")])
    backend.channel.healthy = False  # what an unstarted Google channel reports
    settings = settings.model_copy(update={"push_restart_timeout_s": 0.05})
    app = create_app(assemble_services(backend, settings), token=None)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app), base_url="http://gw") as client,
    ):
        health = await client.get("/v1/health")
        assert health.status_code == 503
        assert health.json()["status"] == "degraded"
        locate = await client.post("/v1/devices/d1/locate", json={})
        assert locate.status_code == 503
        assert locate.json()["code"] == "push_unavailable"


async def test_failed_start_ends_degraded_then_down_and_gives_up(settings: GatewaySettings) -> None:
    gave_up = asyncio.Event()
    settings = settings.model_copy(
        update={
            "push_startup_grace_s": 0,
            "push_check_interval_s": 0.02,
            "push_exit_after_s": 0.2,
        }
    )
    backend = RaisingStart()
    backend.channel.healthy = False
    app = create_app(assemble_services(backend, settings, on_give_up=gave_up.set), token=None)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app), base_url="http://gw") as client,
    ):
        assert (await client.get("/v1/health")).json()["status"] == "degraded"
        async with asyncio.timeout(5):
            await gave_up.wait()
        health = await client.get("/v1/health")
        assert health.status_code == 503
        assert health.json()["status"] == "down"
