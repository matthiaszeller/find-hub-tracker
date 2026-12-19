import json

import httpx
import pytest
from findhub_contract import (
    DeviceNotFound,
    GatewayClient,
    GatewayUnreachable,
    HealthStatus,
)

from findhub_tracker.source import GatewaySource

PROBLEM = {
    "type": "https://findhub.invalid/problems/device_not_found",
    "title": "Device not found",
    "status": 404,
    "code": "device_not_found",
}


def _source(handler: httpx.MockTransport | object) -> GatewaySource:
    assert isinstance(handler, httpx.MockTransport)
    client = GatewayClient("http://gw/v1", transport=handler)
    return GatewaySource(client, locate_timeout_s=30)


async def test_health_and_devices() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/health":
            return httpx.Response(
                200,
                json={
                    "status": "ok",
                    "version": "1",
                    "auth": {"state": "ok"},
                    "push": {"connected": True},
                },
            )
        return httpx.Response(200, json={"devices": [{"id": "d1", "name": "Keys"}]})

    src = _source(httpx.MockTransport(handler))
    assert (await src.health()).status == HealthStatus.OK
    devices = await src.devices()
    assert [d.id for d in devices] == ["d1"]


async def test_locate_sends_timeout_and_parses() -> None:
    bodies: list[object] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        assert request.url.raw_path == b"/v1/devices/d%201/locate"
        return httpx.Response(
            200,
            json={
                "device_id": "d 1",
                "requested_at": "2026-01-01T00:00:00Z",
                "completed_at": "2026-01-01T00:00:05Z",
                "reports": [],
            },
        )

    result = await _source(httpx.MockTransport(handler)).locate("d 1")
    assert result.device_id == "d 1"
    assert bodies == [{"timeout_s": 30}]


async def test_problem_maps_to_error() -> None:
    src = _source(httpx.MockTransport(lambda r: httpx.Response(404, json=PROBLEM)))
    with pytest.raises(DeviceNotFound):
        await src.locate("x")


async def test_transport_error_is_unreachable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    src = _source(httpx.MockTransport(handler))
    with pytest.raises(GatewayUnreachable):
        await src.health()
