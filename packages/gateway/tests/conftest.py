import importlib.util
import socket
import sys
from collections.abc import AsyncIterator, Iterator
from ipaddress import ip_address
from pathlib import Path
from types import ModuleType

import pytest
from findhub_contract import Device
from httpx import ASGITransport, AsyncClient

from findhub_gateway.api.app import create_app
from findhub_gateway.app.settings import GatewaySettings
from findhub_gateway.app.wiring import assemble_services

from .fakes import FakeGoogle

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
    app = create_app(assemble_services(fake, settings), token=None)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app), base_url="http://gw") as c,
    ):
        yield c


@pytest.fixture(scope="session")
def capture_script() -> ModuleType:
    """The ``scripts/capture_fixtures.py`` module (anonymizer and fixture helpers)."""
    path = Path(__file__).resolve().parents[1] / "scripts" / "capture_fixtures.py"
    spec = importlib.util.spec_from_file_location("capture_fixtures_under_test", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module
