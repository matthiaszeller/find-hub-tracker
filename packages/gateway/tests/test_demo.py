import random

from findhub_contract import AuthState, Device

from findhub_gateway.app.settings import GatewaySettings
from findhub_gateway.app.wiring import build_backend
from findhub_gateway.clock import utcnow
from findhub_gateway.demo import DemoBackend


def _demo() -> DemoBackend:
    return DemoBackend(now=utcnow, rng=random.Random(1))


def test_build_backend_fake_is_the_demo() -> None:
    assert isinstance(build_backend(GatewaySettings(gateway_backend="fake")), DemoBackend)


async def test_demo_serves_two_devices_and_reports_ok() -> None:
    demo = _demo()
    devices = await demo.list_devices()
    assert [d.id for d in devices] == ["demo-1", "demo-2"]
    assert all(isinstance(d, Device) for d in devices)
    assert demo.auth_state() is AuthState.OK
    channel = demo.push_channel()
    assert channel is not None and channel.snapshot().healthy


async def test_demo_locate_walks() -> None:
    demo = _demo()
    a = await demo.locate("demo-1", "Keys")
    b = await demo.locate("demo-1", "Keys")
    assert a and b and a[0].latitude != b[0].latitude
    assert await demo.locate("unknown", "x") == []
