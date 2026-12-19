"""Round trip: the real contract ``GatewayClient`` against ``create_app`` over ASGI.

Keeps both sides of the HTTP contract honest: the client sees the codes and statuses the
gateway really sends, not the ones a hand-written mock assumes.
"""

from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime

import pytest
from findhub_contract import (
    PROBLEM_STATUS,
    AuthRequired,
    AuthState,
    DecryptFailed,
    DeviceNotFound,
    GatewayClient,
    HealthStatus,
    InternalError,
    LocateTimeout,
    LocationReport,
    ProblemCode,
    PushUnavailable,
    ReportSource,
    ReportStatus,
    Unauthorized,
    UpstreamError,
)
from findhub_contract import GatewayError as ClientError
from findhub_gateway.api import create_app
from findhub_gateway.errors import GatewayError
from findhub_gateway.fake import FakeGoogle
from findhub_gateway.settings import GatewaySettings
from httpx import ASGITransport
from pydantic import SecretStr

TOKEN = "s3cret"


type ClientFactory = Callable[[str | None], GatewayClient]


@pytest.fixture
async def make_client(fake: FakeGoogle) -> AsyncIterator[ClientFactory]:
    """Build clients, with the given bearer token, for one app that requires ``TOKEN``."""
    app = create_app(GatewaySettings(gateway_token=SecretStr(TOKEN)), fake)
    clients: list[GatewayClient] = []

    def make(token: str | None) -> GatewayClient:
        client = GatewayClient("http://gw/v1", token=token, transport=ASGITransport(app))
        clients.append(client)
        return client

    async with app.router.lifespan_context(app):
        yield make
        for client in clients:
            await client.aclose()


@pytest.fixture
def gateway_client(make_client: ClientFactory) -> GatewayClient:
    return make_client(TOKEN)


async def test_health(gateway_client: GatewayClient) -> None:
    health = await gateway_client.health()
    assert health.status is HealthStatus.OK
    assert health.auth.state is AuthState.OK


async def test_devices(gateway_client: GatewayClient) -> None:
    devices = await gateway_client.devices()
    assert [(d.id, d.name, d.type) for d in devices] == [("d1", "Keys", "keys")]


async def test_locate_ok(gateway_client: GatewayClient, fake: FakeGoogle) -> None:
    fake.reports["d1"] = [
        LocationReport(
            observed_at=datetime(2026, 1, 1, tzinfo=UTC),
            latitude=1.0,
            longitude=2.0,
            source=ReportSource.OWN,
            status=ReportStatus.LAST_KNOWN,
        )
    ]
    result = await gateway_client.locate("d1", timeout_s=10)
    assert result.device_id == "d1"
    assert [(r.latitude, r.longitude) for r in result.reports] == [(1.0, 2.0)]


async def test_wrong_token(make_client: ClientFactory) -> None:
    with pytest.raises(Unauthorized) as info:
        await make_client("nope").devices()
    assert (info.value.code, info.value.status) == ("unauthorized", 401)


async def test_health_when_auth_revoked(gateway_client: GatewayClient, fake: FakeGoogle) -> None:
    fake.state = AuthState.REVOKED
    health = await gateway_client.health()
    assert health.status is not HealthStatus.OK
    assert health.auth.state is AuthState.REVOKED


# Codes the fake can raise from locate. ``unauthorized`` is covered by the bad-token test.
# ``invalid_request`` cannot be produced: the client validates the timeout before sending
# (C-05), so the gateway never receives a bad body.
_FROM_BACKEND: list[tuple[ProblemCode, type[ClientError]]] = [
    (ProblemCode.DEVICE_NOT_FOUND, DeviceNotFound),
    (ProblemCode.UPSTREAM_ERROR, UpstreamError),
    (ProblemCode.AUTH_REQUIRED, AuthRequired),
    (ProblemCode.PUSH_UNAVAILABLE, PushUnavailable),
    (ProblemCode.LOCATE_TIMEOUT, LocateTimeout),
    (ProblemCode.DECRYPT_FAILED, DecryptFailed),
    (ProblemCode.INTERNAL_ERROR, InternalError),
]


@pytest.mark.parametrize(("code", "expected"), _FROM_BACKEND)
async def test_backend_problem_reaches_client(
    gateway_client: GatewayClient, fake: FakeGoogle, code: ProblemCode, expected: type[ClientError]
) -> None:
    fake.error["d1"] = GatewayError(code, "scripted")
    with pytest.raises(expected) as info:
        await gateway_client.locate("d1")
    assert type(info.value) is expected
    assert (info.value.code, info.value.status) == (code.value, PROBLEM_STATUS[code])


async def test_auth_required(gateway_client: GatewayClient, fake: FakeGoogle) -> None:
    fake.state = AuthState.REVOKED
    with pytest.raises(AuthRequired) as info:
        await gateway_client.locate("d1")
    assert (info.value.code, info.value.status) == ("auth_required", 503)


async def test_device_not_found(gateway_client: GatewayClient) -> None:
    with pytest.raises(DeviceNotFound) as info:
        await gateway_client.locate("zzz")
    assert (info.value.code, info.value.status) == ("device_not_found", 404)


async def test_locate_timeout(gateway_client: GatewayClient, fake: FakeGoogle) -> None:
    fake.error["d1"] = GatewayError(ProblemCode.LOCATE_TIMEOUT, "no answer")
    with pytest.raises(LocateTimeout) as info:
        await gateway_client.locate("d1")
    assert (info.value.code, info.value.status) == ("locate_timeout", 504)
