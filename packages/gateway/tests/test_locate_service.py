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
from findhub_gateway.devices import DeviceCatalog
from findhub_gateway.errors import GatewayError
from findhub_gateway.fake import FakeGoogle
from findhub_gateway.locate import LocateService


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
    with pytest.raises(GatewayError) as exc:
        await svc.locate("b", 1)
    assert exc.value.code is ProblemCode.LOCATE_TIMEOUT
    await first
    assert fake.locate_calls.get("b", 0) == 0
    assert svc.in_flight() == 0


async def test_joiner_times_out_creator_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeGoogle([Device(id="d1", name="Keys")])
    fake.delay_s["d1"] = 0.3
    fake.reports["d1"] = [report(1)]
    svc = make(fake)

    real_timeout = asyncio.timeout
    # joiner uses a fractional deadline: patch asyncio.timeout only for the second call
    creator = asyncio.create_task(svc.locate("d1", 5))
    await asyncio.sleep(0.02)
    monkeypatch.setattr(asyncio, "timeout", lambda _s: real_timeout(0.05))
    with pytest.raises(GatewayError) as exc:
        await svc.locate("d1", 5)
    monkeypatch.undo()
    assert exc.value.code is ProblemCode.LOCATE_TIMEOUT
    result = await creator
    assert len(result.reports) == 1
    assert fake.locate_calls["d1"] == 1


async def test_backend_error_propagates_to_all() -> None:
    fake = FakeGoogle([Device(id="d1", name="Keys")])
    fake.delay_s["d1"] = 0.02
    fake.error["d1"] = GatewayError(ProblemCode.DECRYPT_FAILED, "bad key")
    svc = make(fake)
    outcomes = await asyncio.gather(
        svc.locate("d1", 5), svc.locate("d1", 5), return_exceptions=True
    )
    for o in outcomes:
        assert isinstance(o, GatewayError)
        assert o.code is ProblemCode.DECRYPT_FAILED
    assert svc.in_flight() == 0


async def test_unknown_device() -> None:
    svc = make(FakeGoogle([]))
    with pytest.raises(GatewayError) as exc:
        await svc.locate("nope", 5)
    assert exc.value.code is ProblemCode.DEVICE_NOT_FOUND


async def test_push_not_ready_and_auth() -> None:
    fake = FakeGoogle([Device(id="d1", name="Keys")])
    svc = make(fake, ready=False)
    with pytest.raises(GatewayError) as exc:
        await svc.locate("d1", 5)
    assert exc.value.code is ProblemCode.PUSH_UNAVAILABLE
    fake.state = AuthState.REVOKED
    with pytest.raises(GatewayError) as exc:
        await svc.locate("d1", 5)
    assert exc.value.code is ProblemCode.AUTH_REQUIRED
    assert fake.locate_calls == {}
