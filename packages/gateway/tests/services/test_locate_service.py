import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from findhub_contract import (
    AuthState,
    Device,
    LocationReport,
    ProblemCode,
    ReportSource,
    ReportStatus,
)

from findhub_gateway.errors import ProblemError
from findhub_gateway.services.devices import DeviceCatalog
from findhub_gateway.services.locate import LocateService

from ..fakes import FakeGoogle


def report(minutes_ago: int, lat: float = 48.0) -> LocationReport:
    return LocationReport(
        observed_at=datetime.now(UTC) - timedelta(minutes=minutes_ago),
        latitude=lat,
        longitude=11.0,
        source=ReportSource.NETWORK,
        status=ReportStatus.CROWDSOURCED,
    )


def make(fake: FakeGoogle, *, cap: int = 4, ready: bool = True) -> LocateService:
    catalog = DeviceCatalog(fake, ttl_s=60, timeout_s=5)
    return LocateService(fake, catalog, max_concurrent=cap, push_ready=lambda: ready)


async def test_coalesces_concurrent_calls() -> None:
    fake = FakeGoogle([Device(id="d1", name="Keys")])
    fake.delay_s["d1"] = 0.05
    recent = report(1)
    fake.reports["d1"] = [report(10), recent, recent.model_copy()]
    svc = make(fake)
    results = await asyncio.gather(*(svc.locate("d1", 5) for _ in range(5)))
    assert fake.locate_calls["d1"] == 1
    assert all(r.reports == results[0].reports for r in results)
    # newest first, duplicate dropped
    assert len(results[0].reports) == 2
    assert results[0].reports[0].observed_at > results[0].reports[1].observed_at
    assert svc.in_flight() == 0


async def test_concurrency_cap() -> None:
    devices = [Device(id=f"d{i}", name=f"n{i}") for i in range(6)]
    fake = FakeGoogle(devices)
    running = 0
    peak = 0
    orig = fake.locate

    async def tracked(device_id: str, name: str) -> list[LocationReport]:
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        try:
            return await orig(device_id, name)
        finally:
            running -= 1

    fake.locate = tracked  # type: ignore[method-assign]
    for d in devices:
        fake.delay_s[d.id] = 0.03
    svc = make(fake, cap=2)
    await asyncio.gather(*(svc.locate(d.id, 5) for d in devices))
    assert peak == 2
    assert svc.in_flight() == 0


async def test_queued_call_times_out() -> None:
    fake = FakeGoogle([Device(id="a", name="a"), Device(id="b", name="b")])
    fake.delay_s["a"] = 1.3
    svc = make(fake, cap=1)
    first = asyncio.create_task(svc.locate("a", 5))
    await asyncio.sleep(0.02)
    with pytest.raises(ProblemError) as exc:
        await svc.locate("b", 1)
    assert exc.value.code is ProblemCode.LOCATE_TIMEOUT
    await first
    assert fake.locate_calls.get("b", 0) == 0
    assert svc.in_flight() == 0


async def test_joiner_outlives_creator_timeout() -> None:
    fake = FakeGoogle([Device(id="d1", name="Keys")])
    fake.delay_s["d1"] = 1.3
    fake.reports["d1"] = [report(1)]
    svc = make(fake)
    first = asyncio.create_task(svc.locate("d1", 1))
    await asyncio.sleep(0.02)
    joiner = await svc.locate("d1", 3)
    assert len(joiner.reports) == 1
    with pytest.raises(ProblemError) as exc:
        await first
    assert exc.value.code is ProblemCode.LOCATE_TIMEOUT
    assert exc.value.title == "No location reply within 1 s"
    assert fake.locate_calls["d1"] == 1


async def test_creator_succeeds_when_joiner_times_out() -> None:
    fake = FakeGoogle([Device(id="d1", name="Keys")])
    fake.delay_s["d1"] = 1.3
    fake.reports["d1"] = [report(1)]
    svc = make(fake)
    creator = asyncio.create_task(svc.locate("d1", 3))
    await asyncio.sleep(0.02)
    with pytest.raises(ProblemError) as exc:
        await svc.locate("d1", 1)
    assert exc.value.code is ProblemCode.LOCATE_TIMEOUT
    assert exc.value.title == "No location reply within 1 s"
    assert len((await creator).reports) == 1
    assert fake.locate_calls["d1"] == 1


async def test_shared_task_cancelled_when_last_waiter_leaves() -> None:
    fake = FakeGoogle([Device(id="d1", name="Keys")])
    cancelled = asyncio.Event()

    async def hang(device_id: str, name: str) -> list[LocationReport]:
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise
        return []

    fake.locate = hang  # type: ignore[method-assign]
    svc = make(fake)
    a = asyncio.create_task(svc.locate("d1", 5))
    await asyncio.sleep(0.02)
    b = asyncio.create_task(svc.locate("d1", 5))
    await asyncio.sleep(0.02)
    a.cancel()
    await asyncio.sleep(0.02)
    assert not cancelled.is_set()  # b still waits
    assert svc.in_flight() == 1
    b.cancel()
    async with asyncio.timeout(1):
        await cancelled.wait()
    assert svc.in_flight() == 0


async def test_backend_error_propagates_to_all() -> None:
    fake = FakeGoogle([Device(id="d1", name="Keys")])
    fake.delay_s["d1"] = 0.02
    fake.error["d1"] = ProblemError(ProblemCode.DECRYPT_FAILED, "bad key")
    svc = make(fake)
    outcomes = await asyncio.gather(
        svc.locate("d1", 5), svc.locate("d1", 5), return_exceptions=True
    )
    for o in outcomes:
        assert isinstance(o, ProblemError)
        assert o.code is ProblemCode.DECRYPT_FAILED
    assert svc.in_flight() == 0


async def test_unknown_device() -> None:
    svc = make(FakeGoogle([]))
    with pytest.raises(ProblemError) as exc:
        await svc.locate("nope", 5)
    assert exc.value.code is ProblemCode.DEVICE_NOT_FOUND


async def test_push_not_ready_and_auth() -> None:
    fake = FakeGoogle([Device(id="d1", name="Keys")])
    svc = make(fake, ready=False)
    with pytest.raises(ProblemError) as exc:
        await svc.locate("d1", 5)
    assert exc.value.code is ProblemCode.PUSH_UNAVAILABLE
    fake.state = AuthState.REVOKED
    with pytest.raises(ProblemError) as exc:
        await svc.locate("d1", 5)
    assert exc.value.code is ProblemCode.AUTH_REQUIRED
    assert fake.locate_calls == {}
