import socket
from collections.abc import AsyncIterator, Iterator
from ipaddress import ip_address

import pytest
from findhub_contract import Device
from findhub_gateway.api import create_app
from findhub_gateway.fake import FakeGoogle
from findhub_gateway.settings import GatewaySettings
from httpx import ASGITransport, AsyncClient

_real_connect = socket.socket.connect


def _is_loopback(address: object) -> bool:
    if not isinstance(address, tuple) or not address:
        return True  # AF_UNIX etc.
    host = address[0]
    try:
        return isinstance(host, str) and ip_address(host).is_loopback
    except ValueError:
        return host == "localhost"


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    def guarded(self: socket.socket, address: object) -> None:
        if self.family in (socket.AF_INET, socket.AF_INET6) and not _is_loopback(address):
            raise RuntimeError(f"network access blocked in tests: {address!r}")
        _real_connect(self, address)  # type: ignore[arg-type]

    monkeypatch.setattr(socket.socket, "connect", guarded)
    yield


@pytest.fixture
def settings() -> GatewaySettings:
    return GatewaySettings(gateway_backend="fake")


@pytest.fixture
def fake() -> FakeGoogle:
    return FakeGoogle([Device(id="d1", name="Keys", type="keys")])


@pytest.fixture
async def client(settings: GatewaySettings, fake: FakeGoogle) -> AsyncIterator[AsyncClient]:
    app = create_app(settings, fake)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app), base_url="http://gw") as c,
    ):
        yield c
