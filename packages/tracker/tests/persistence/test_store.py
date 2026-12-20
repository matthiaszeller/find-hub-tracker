"""Store tests on in-memory and file SQLite."""

from dataclasses import fields, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import insert, select
from sqlalchemy.exc import IntegrityError, StatementError

from findhub_tracker.domain.models import DeviceInfo, LocationFix
from findhub_tracker.persistence.database import devices_table, fixes_table
from findhub_tracker.persistence.store import Store

T0 = datetime(2026, 1, 1, 12, tzinfo=UTC)


def dev(i: str = "d1", name: str = "Phone") -> DeviceInfo:
    return DeviceInfo(i, name, "phone", "Acme", "X1", T0)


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
        altitude_m=None,
        accuracy_m=10.0,
        source=source,
        status="ok",
        semantic_label=label,
        battery_pct=50,
    )


@pytest.fixture(params=["memory", "file"])
def store(request: pytest.FixtureRequest, tmp_path: Path) -> Store:
    url = "sqlite://" if request.param == "memory" else f"sqlite:///{tmp_path}/sub/t.db"
    s = Store.from_url(url)
    s.upsert_devices([dev("d1"), dev("d2", "Watch")])
    return s


def test_file_url_creates_parent(tmp_path: Path) -> None:
    Store.from_url(f"sqlite:///{tmp_path}/a/b/t.db")
    assert (tmp_path / "a/b/t.db").exists()


def test_upsert_devices_updates(store: Store) -> None:
    later = T0 + timedelta(days=1)
    store.upsert_devices([DeviceInfo("d1", "Renamed", "phone", None, None, later)])
    d1 = next(d for d in store.devices() if d.id == "d1")
    assert d1.name == "Renamed"
    assert d1.manufacturer is None
    assert d1.last_listed_at == later
    assert len(store.devices()) == 2
    with store._engine.connect() as conn:
        first_seen = conn.execute(
            select(devices_table.c.first_seen_at).where(devices_table.c.id == "d1")
        ).scalar_one()
    assert first_seen == dev("d1").last_listed_at


def test_dedup_and_round_trip(store: Store) -> None:
    f = fix(0)
    assert store.save_fixes([f]) == 1
    assert store.save_fixes([f, fix(5)]) == 1
    assert store.save_fixes([fix(0, source="other")]) == 1
    got = store.last_fix("d1")
    assert got is not None
    assert got.observed_at.tzinfo is not None
    assert store.history("d1")[-1] == f


def test_batch_prefers_coordinates(store: Store) -> None:
    store.save_fixes([fix(0, lat=None, label="Home"), fix(0)])
    (only,) = store.history("d1")
    assert only.has_coordinates


def test_history_order_and_filters(store: Store) -> None:
    store.save_fixes([fix(m) for m in (0, 10, 20, 30)] + [fix(15, device_id="d2")])
    mins = [int((f.observed_at - T0).total_seconds() // 60) for f in store.history("d1")]
    assert mins == [30, 20, 10, 0]
    assert len(store.history()) == 5
    since, until = T0 + timedelta(minutes=10), T0 + timedelta(minutes=30)
    assert len(store.history("d1", since=since, until=until)) == 2
    assert len(store.history("d1", limit=1)) == 1


def test_last_fix_with_coordinates(store: Store) -> None:
    store.save_fixes([fix(0), fix(10, lat=None, label="Home")])
    assert store.last_fix("d1") is not None
    assert store.last_fix("d1", with_coordinates=False).semantic_label == "Home"  # type: ignore[union-attr]
    c = store.last_fix("d1", with_coordinates=True)
    assert c is not None
    assert c.has_coordinates
    assert store.last_fix("d2") is None


def test_counts_and_prune(store: Store) -> None:
    store.save_fixes([fix(0), fix(10), fix(20, device_id="d2")])
    assert store.fix_counts() == {"d1": 2, "d2": 1}
    assert store.prune(T0 + timedelta(minutes=15)) == 2
    assert store.fix_counts() == {"d2": 1}


def test_naive_datetime_rejected(store: Store) -> None:
    with pytest.raises(StatementError, match="naive"):
        store.save_fixes([replace(fix(0), observed_at=datetime(2026, 1, 1))])


def test_foreign_key_enforced(store: Store) -> None:
    with pytest.raises(IntegrityError):
        store.save_fixes([fix(0, device_id="ghost")])
    with store._engine.begin() as conn, pytest.raises(IntegrityError):
        conn.execute(
            insert(fixes_table).values(
                device_id="ghost", observed_at=T0, received_at=T0, source="s", status="ok"
            )
        )


def test_tables_match_domain_types() -> None:
    fix_cols = {c.name for c in fixes_table.columns}
    assert fix_cols == {f.name for f in fields(LocationFix)} | {"id"}
    dev_cols = {c.name for c in devices_table.columns}
    assert dev_cols == {f.name for f in fields(DeviceInfo)} | {"first_seen_at"}
