import asyncio

import pytest
from findhub_contract import Device, ProblemCode
from findhub_gateway.devices import DeviceCatalog
from findhub_gateway.errors import ProblemError
from findhub_gateway.fake import FakeGoogle


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def make(fake: FakeGoogle, clock: Clock, timeout_s: float = 5) -> DeviceCatalog:
    return DeviceCatalog(fake, ttl_s=300, timeout_s=timeout_s, clock=clock)


async def test_cached_until_ttl() -> None:
    fake, clock = FakeGoogle([Device(id="a", name="A")]), Clock()
    cat = make(fake, clock)
    await cat.list()
    await cat.list()
    assert fake.list_calls == 1
    clock.now = 301
    await cat.list()
    assert fake.list_calls == 2


async def test_refresh_bypasses() -> None:
    fake, clock = FakeGoogle([Device(id="a", name="A")]), Clock()
    cat = make(fake, clock)
    await cat.list()
    await cat.list(refresh=True)
    assert fake.list_calls == 2


async def test_single_flight() -> None:
    fake = FakeGoogle([Device(id="a", name="A")])
    fake.devices_delay_s = 0.05
    cat = make(fake, Clock())
    results = await asyncio.gather(*(cat.list(refresh=True) for _ in range(5)))
    assert fake.list_calls == 1
    assert all(r == results[0] for r in results)


async def test_get_miss_forces_one_refresh() -> None:
    fake, clock = FakeGoogle([Device(id="a", name="A")]), Clock()
    cat = make(fake, clock)
    await cat.list()
    fake.devices.append(Device(id="b", name="B"))
    assert (await cat.get("b")).name == "B"
    assert fake.list_calls == 2
    with pytest.raises(ProblemError) as ei:
        await cat.get("zzz")
    assert ei.value.code is ProblemCode.DEVICE_NOT_FOUND
    assert fake.list_calls == 3


async def test_timeout_maps_to_upstream_error() -> None:
    fake = FakeGoogle()
    fake.devices_delay_s = 1
    cat = make(fake, Clock(), timeout_s=0.01)
    with pytest.raises(ProblemError) as ei:
        await cat.list()
    assert ei.value.code is ProblemCode.UPSTREAM_ERROR


async def test_backend_error_not_cached() -> None:
    fake = FakeGoogle()
    fake.devices_error = ProblemError(ProblemCode.UPSTREAM_ERROR)
    cat = make(fake, Clock())
    with pytest.raises(ProblemError):
        await cat.list()
    fake.devices_error = None
    assert await cat.list() == []
