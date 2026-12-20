"""Query tests on in-memory and file SQLite."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy.exc import IntegrityError, StatementError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from findhub_tracker.domain.models import LocationFix, TrackedDevice
from findhub_tracker.persistence import queries
from findhub_tracker.persistence.database import (
    SessionFactory,
    create_engine,
    create_schema,
    create_session_factory,
)

T0 = datetime(2026, 1, 1, 12, tzinfo=UTC)


def dev(i: str = "d1", name: str = "Phone", listed_at: datetime = T0) -> TrackedDevice:
    return TrackedDevice(
        id=i,
        name=name,
        type="phone",
        manufacturer="Acme",
        model="X1",
        first_seen_at=listed_at,
        last_listed_at=listed_at,
    )


def fix(
    minutes: int = 0,
    *,
    device_id: str = "d1",
    source: str = "crowdsourced",
    lat: float | None = 50.0,
    label: str | None = None,
) -> LocationFix:
    return LocationFix(
        device_id=device_id,
        observed_at=T0 + timedelta(minutes=minutes),
        received_at=T0 + timedelta(hours=1),
        latitude=lat,
        longitude=8.0 if lat is not None else None,
        accuracy_m=10.0,
        source=source,
        status="ok",
        semantic_label=label,
        battery_pct=50,
    )


@pytest.fixture(params=["memory", "file"])
async def session(request: pytest.FixtureRequest, tmp_path: Path) -> AsyncIterator[AsyncSession]:
    url = "sqlite://" if request.param == "memory" else f"sqlite:///{tmp_path}/sub/t.db"
    engine = create_engine(url)
    await create_schema(engine)
    async with create_session_factory(engine)() as session, session.begin():
        await queries.upsert_devices(session, [dev("d1"), dev("d2", "Watch")])
        yield session
    await engine.dispose()


async def test_file_schema_creates_parent(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path}/a/b/t.db")
    await create_schema(engine)
    await engine.dispose()
    assert (tmp_path / "a/b/t.db").exists()


async def test_upsert_devices_updates_but_keeps_first_seen(session: AsyncSession) -> None:
    later = T0 + timedelta(days=1)
    renamed = TrackedDevice(
        id="d1", name="Renamed", type="phone", first_seen_at=later, last_listed_at=later
    )
    await queries.upsert_devices(session, [renamed])
    d1 = next(d for d in await queries.list_devices(session) if d.id == "d1")
    assert d1.name == "Renamed"
    assert d1.manufacturer is None
    assert d1.last_listed_at == later
    assert d1.first_seen_at == T0
    assert len(await queries.list_devices(session)) == 2


async def test_dedup_and_round_trip(session: AsyncSession) -> None:
    f = fix(0)
    assert await queries.save_fixes(session, [f]) == 1
    assert await queries.save_fixes(session, [fix(0), fix(5)]) == 1
    assert await queries.save_fixes(session, [fix(0, source="other")]) == 1
    got = await queries.find_last_fix(session, "d1")
    assert got is not None
    assert got.observed_at.tzinfo is not None
    stored = (await queries.list_fixes(session, "d1"))[-1]
    assert stored.model_dump(exclude={"id"}) == f.model_dump(exclude={"id"})


async def test_batch_prefers_coordinates(session: AsyncSession) -> None:
    await queries.save_fixes(session, [fix(0, lat=None, label="Home"), fix(0)])
    (only,) = await queries.list_fixes(session, "d1")
    assert only.has_coordinates


async def test_history_order_and_filters(session: AsyncSession) -> None:
    await queries.save_fixes(session, [fix(m) for m in (0, 10, 20, 30)] + [fix(15, device_id="d2")])
    fixes = await queries.list_fixes(session, "d1")
    mins = [int((f.observed_at - T0).total_seconds() // 60) for f in fixes]
    assert mins == [30, 20, 10, 0]
    assert len(await queries.list_fixes(session)) == 5
    since, until = T0 + timedelta(minutes=10), T0 + timedelta(minutes=30)
    assert len(await queries.list_fixes(session, "d1", since=since, until=until)) == 2
    assert len(await queries.list_fixes(session, "d1", limit=1)) == 1


async def test_last_fix_with_coordinates(session: AsyncSession) -> None:
    await queries.save_fixes(session, [fix(0), fix(10, lat=None, label="Home")])
    latest = await queries.find_last_fix(session, "d1")
    assert latest is not None
    assert latest.semantic_label == "Home"
    c = await queries.find_last_fix(session, "d1", with_coordinates=True)
    assert c is not None
    assert c.has_coordinates
    assert await queries.find_last_fix(session, "d2") is None


async def test_counts_and_prune(session: AsyncSession) -> None:
    await queries.save_fixes(session, [fix(0), fix(10), fix(20, device_id="d2")])
    assert await queries.count_fixes(session) == {"d1": 2, "d2": 1}
    assert await queries.prune_fixes(session, T0 + timedelta(minutes=15)) == 2
    assert await queries.count_fixes(session) == {"d2": 1}


async def test_naive_datetime_rejected(session: AsyncSession) -> None:
    naive = fix(0)
    naive.observed_at = datetime(2026, 1, 1)
    with pytest.raises(StatementError, match="naive"):
        await queries.save_fixes(session, [naive])


async def test_foreign_key_enforced(session: AsyncSession) -> None:
    with pytest.raises(IntegrityError):
        await queries.save_fixes(session, [fix(0, device_id="ghost")])


async def test_first_seen_at_is_readable(session: AsyncSession) -> None:
    d1 = (await session.exec(select(TrackedDevice).where(TrackedDevice.id == "d1"))).one()
    assert d1.first_seen_at == T0


async def test_uncommitted_writes_roll_back(sessions: SessionFactory) -> None:
    with pytest.raises(RuntimeError):
        async with sessions() as session, session.begin():
            await queries.upsert_devices(session, [dev("d1")])
            raise RuntimeError("boom")
    async with sessions() as session:
        assert await queries.list_devices(session) == []
