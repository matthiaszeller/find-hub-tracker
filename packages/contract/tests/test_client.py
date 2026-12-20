import json
from collections.abc import Callable

import httpx
import pytest

from findhub_contract import (
    BAD_RESPONSE_CODE,
    DEFAULT_LOCATE_TIMEOUT_S,
    DEFAULT_REQUEST_TIMEOUT_S,
    PROBLEM_STATUS,
    PROBLEM_TYPE_BASE,
    GatewayClient,
    GatewayError,
    GatewayUnreachable,
    HealthStatus,
    ProblemCode,
)
from findhub_contract.client import _LOCATE_HTTP_MARGIN_S

HEALTH = {
    "status": "down",
    "version": "0.1.0",
    "auth": {"state": "revoked"},
    "push": {"connected": False, "last_message_at": None, "restarts": 2},
}


def client(
    handler: Callable[[httpx.Request], httpx.Response],
    *,
    locate_timeout_s: int = DEFAULT_LOCATE_TIMEOUT_S,
) -> GatewayClient:
    http = httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url="http://gw/v1/",
        timeout=DEFAULT_REQUEST_TIMEOUT_S,
    )
    return GatewayClient(http, locate_timeout_s=locate_timeout_s)


def problem(code: str, status: int) -> httpx.Response:
    return httpx.Response(
        status,
        json={
            "type": PROBLEM_TYPE_BASE + code,
            "title": "t",
            "status": status,
            "code": code,
            "detail": "d",
        },
        headers={"content-type": "application/problem+json"},
    )


@pytest.mark.parametrize("code", list(ProblemCode))
async def test_every_problem_code_maps_to_code_and_status(code: ProblemCode) -> None:
    async with client(lambda r: problem(code, PROBLEM_STATUS[code])) as c:
        with pytest.raises(GatewayError) as info:
            await c.devices()
    assert type(info.value) is GatewayError
    assert info.value.code == code
    assert info.value.status == PROBLEM_STATUS[code]
    assert info.value.title == "t"
    assert info.value.detail == "d"


async def test_status_is_the_http_status_not_the_body_status() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = {"type": "t", "title": "t", "status": 418, "code": "device_not_found"}
        return httpx.Response(404, json=body)

    async with client(handler) as c:
        with pytest.raises(GatewayError) as info:
            await c.devices()
    assert info.value.status == 404


async def test_unknown_code_is_plain_gateway_error() -> None:
    async with client(lambda r: problem("brand_new", 418)) as c:
        with pytest.raises(GatewayError) as info:
            await c.devices()
    assert type(info.value) is GatewayError
    assert (info.value.code, info.value.status) == ("brand_new", 418)


async def test_health_503_body_parsed() -> None:
    async with client(lambda r: httpx.Response(503, json=HEALTH)) as c:
        health = await c.health()
    assert health.status is HealthStatus.DOWN
    assert health.push.restarts == 2


async def test_health_non_json_5xx_is_bad_response() -> None:
    async with client(lambda r: httpx.Response(503, text="<html>bad gateway</html>")) as c:
        with pytest.raises(GatewayError) as info:
            await c.health()
    assert (info.value.code, info.value.status) == (BAD_RESPONSE_CODE, 503)


async def test_connect_error_is_unreachable() -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    async with client(boom) as c:
        with pytest.raises(GatewayUnreachable) as info:
            await c.devices()
    assert info.value.code == "unreachable"
    assert info.value.status is None


async def test_client_timeout_is_unreachable() -> None:
    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow")

    async with client(slow) as c:
        with pytest.raises(GatewayUnreachable):
            await c.health()


async def test_non_problem_error_body_is_bad_response() -> None:
    async with client(lambda r: httpx.Response(500, text="oops")) as c:
        with pytest.raises(GatewayError) as info:
            await c.devices()
    assert (info.value.code, info.value.status) == (BAD_RESPONSE_CODE, 500)
    assert not isinstance(info.value, GatewayUnreachable)
    assert info.value.detail is not None
    assert "oops" in info.value.detail


async def test_bad_200_body_is_bad_response() -> None:
    async with client(lambda r: httpx.Response(200, json={"nope": 1})) as c:
        with pytest.raises(GatewayError) as info:
            await c.devices()
    assert (info.value.code, info.value.status) == (BAD_RESPONSE_CODE, 200)


async def test_bad_health_200_body_is_bad_response() -> None:
    async with client(lambda r: httpx.Response(200, json={"nope": 1})) as c:
        with pytest.raises(GatewayError) as info:
            await c.health()
    assert info.value.code == BAD_RESPONSE_CODE


async def test_devices_refresh_and_parse() -> None:
    seen: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        return httpx.Response(
            200,
            json={"devices": [{"id": "a", "name": "Keys", "paired_at": "2025-04-02T09:12:00Z"}]},
        )

    async with client(handler) as c:
        devices = await c.devices(refresh=True)
        await c.devices()
    assert devices[0].name == "Keys"
    assert devices[0].paired_at is not None
    assert str(seen[0]) == "http://gw/v1/devices?refresh=true"
    assert str(seen[1]) == "http://gw/v1/devices"


LOCATE = {
    "device_id": "a b/c",
    "requested_at": "2026-12-19T14:03:01Z",
    "completed_at": "2026-12-19T14:03:22Z",
    "reports": [],
}


async def test_locate_quotes_id_sends_body_and_extends_read_timeout() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=LOCATE)

    async with client(handler) as c:
        result = await c.locate("a b/c")
    assert result.reports == []
    assert seen[0].url.raw_path == b"/v1/devices/a%20b%2Fc/locate"
    assert json.loads(seen[0].content) == {"timeout_s": DEFAULT_LOCATE_TIMEOUT_S}
    assert seen[0].extensions["timeout"]["read"] == DEFAULT_LOCATE_TIMEOUT_S + _LOCATE_HTTP_MARGIN_S
    assert seen[0].extensions["timeout"]["connect"] == DEFAULT_REQUEST_TIMEOUT_S


async def test_locate_uses_the_clients_default_timeout() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=LOCATE)

    async with client(handler, locate_timeout_s=30) as c:
        await c.locate("a")
    assert json.loads(seen[0].content) == {"timeout_s": 30}
    assert seen[0].extensions["timeout"]["read"] == 30 + _LOCATE_HTTP_MARGIN_S


@pytest.mark.parametrize("token", [None, "s3cret"])
async def test_from_url_sets_base_url_token_and_timeouts(
    token: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/locate"):
            return httpx.Response(200, json=LOCATE)
        return httpx.Response(200, json={"devices": []})

    real = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw)
    )
    # No trailing slash on purpose: paths must still land under /v1/.
    async with GatewayClient.from_url(
        "http://gw/v1", token=token, request_timeout_s=3, locate_timeout_s=20
    ) as c:
        await c.devices()
        await c.locate("a")
    assert [str(r.url) for r in seen] == ["http://gw/v1/devices", "http://gw/v1/devices/a/locate"]
    expected = f"Bearer {token}" if token else None
    assert [r.headers.get("authorization") for r in seen] == [expected, expected]
    assert seen[0].extensions["timeout"]["connect"] == 3
    assert json.loads(seen[1].content) == {"timeout_s": 20}


@pytest.mark.parametrize("timeout_s", [0, 4, 121])
def test_construction_rejects_out_of_range_locate_timeout(timeout_s: int) -> None:
    with pytest.raises(ValueError):
        GatewayClient(httpx.AsyncClient(), locate_timeout_s=timeout_s)
    with pytest.raises(ValueError):
        GatewayClient.from_url("http://gw/v1", locate_timeout_s=timeout_s)
