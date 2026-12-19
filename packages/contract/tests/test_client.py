import json
from collections.abc import Callable

import httpx
import pytest

from findhub_contract import (
    DEFAULT_LOCATE_TIMEOUT_S,
    DEFAULT_REQUEST_TIMEOUT_S,
    PROBLEM_STATUS,
    PROBLEM_TYPE_BASE,
    AuthRequired,
    DecryptFailed,
    DeviceNotFound,
    GatewayClient,
    GatewayError,
    GatewayUnreachable,
    HealthStatus,
    InternalError,
    InvalidRequest,
    LocateTimeout,
    ProblemCode,
    PushUnavailable,
    Unauthorized,
    UpstreamError,
)
from findhub_contract.client import _LOCATE_HTTP_MARGIN_S

HEALTH = {
    "status": "down",
    "version": "0.1.0",
    "auth": {"state": "revoked"},
    "push": {"connected": False, "last_message_at": None, "restarts": 2},
}


def client(handler: Callable[[httpx.Request], httpx.Response], **kw: object) -> GatewayClient:
    return GatewayClient(
        "http://gw/v1",
        transport=httpx.MockTransport(handler),
        **kw,  # type: ignore[arg-type]
    )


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


EXPECTED = {
    ProblemCode.UNAUTHORIZED: Unauthorized,
    ProblemCode.DEVICE_NOT_FOUND: DeviceNotFound,
    ProblemCode.INVALID_REQUEST: InvalidRequest,
    ProblemCode.UPSTREAM_ERROR: UpstreamError,
    ProblemCode.AUTH_REQUIRED: AuthRequired,
    ProblemCode.PUSH_UNAVAILABLE: PushUnavailable,
    ProblemCode.LOCATE_TIMEOUT: LocateTimeout,
    ProblemCode.DECRYPT_FAILED: DecryptFailed,
    ProblemCode.INTERNAL_ERROR: InternalError,
}


@pytest.mark.parametrize("code", list(ProblemCode))
async def test_every_problem_code_maps_to_its_exception(code: ProblemCode) -> None:
    async with client(lambda r: problem(code, PROBLEM_STATUS[code])) as c:
        with pytest.raises(EXPECTED[code]) as info:
            await c.devices()
    assert type(info.value) is EXPECTED[code]
    assert info.value.code == code
    assert info.value.status == PROBLEM_STATUS[code]
    assert info.value.title == "t"
    assert info.value.detail == "d"


async def test_unknown_code_is_plain_gateway_error() -> None:
    async with client(lambda r: problem("brand_new", 418)) as c:
        with pytest.raises(GatewayError) as info:
            await c.devices()
    assert type(info.value) is GatewayError
    assert info.value.code == "brand_new"


async def test_health_503_body_parsed() -> None:
    async with client(lambda r: httpx.Response(503, json=HEALTH)) as c:
        health = await c.health()
    assert health.status is HealthStatus.DOWN
    assert health.push.restarts == 2


async def test_health_non_json_5xx_is_unreachable() -> None:
    async with client(lambda r: httpx.Response(503, text="<html>bad gateway</html>")) as c:
        with pytest.raises(GatewayUnreachable):
            await c.health()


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


async def test_non_problem_error_body_is_unreachable() -> None:
    async with client(lambda r: httpx.Response(500, text="oops")) as c:
        with pytest.raises(GatewayUnreachable):
            await c.devices()


async def test_bad_200_body_is_unreachable() -> None:
    async with client(lambda r: httpx.Response(200, json={"nope": 1})) as c:
        with pytest.raises(GatewayUnreachable):
            await c.devices()


async def test_bearer_header_sent_only_when_token_set() -> None:
    seen: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("authorization"))
        return httpx.Response(200, json={"devices": []})

    async with client(handler, token="s3cret") as c:
        await c.devices()
    async with client(handler) as c:
        await c.devices()
    assert seen == ["Bearer s3cret", None]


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
        await c.locate("x", timeout_s=30)
    assert result.reports == []
    assert seen[0].url.raw_path == b"/v1/devices/a%20b%2Fc/locate"
    assert json.loads(seen[0].content) == {"timeout_s": DEFAULT_LOCATE_TIMEOUT_S}
    assert seen[0].extensions["timeout"]["read"] == DEFAULT_LOCATE_TIMEOUT_S + _LOCATE_HTTP_MARGIN_S
    assert json.loads(seen[1].content) == {"timeout_s": 30}
    assert seen[1].extensions["timeout"]["read"] == 30 + _LOCATE_HTTP_MARGIN_S
    assert seen[1].extensions["timeout"]["connect"] == DEFAULT_REQUEST_TIMEOUT_S


@pytest.mark.parametrize("timeout_s", [0, 4, 121])
async def test_locate_rejects_out_of_range_timeout(timeout_s: int) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("must not send")

    async with GatewayClient("http://gw/v1", transport=httpx.MockTransport(handler)) as c:
        with pytest.raises(ValueError):
            await c.locate("x", timeout_s=timeout_s)
