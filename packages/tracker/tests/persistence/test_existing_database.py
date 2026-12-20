"""A ``tracker.db`` written by the code before the SQLModel tables still opens and works."""

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from findhub_tracker.domain.models import LocationFix, TrackedDevice
from findhub_tracker.errors import DatabaseMissing
from findhub_tracker.persistence import queries
from findhub_tracker.persistence.database import (
    create_engine,
    create_schema,
    create_session_factory,
    open_existing,
)

# The DDL of the SQLAlchemy Core tables, as ``create_all`` emitted it.
LEGACY_DDL = """
CREATE TABLE devices (
    id VARCHAR NOT NULL, name VARCHAR NOT NULL, type VARCHAR NOT NULL,
    manufacturer VARCHAR, model VARCHAR,
    first_seen_at DATETIME NOT NULL, last_listed_at DATETIME NOT NULL,
    PRIMARY KEY (id)
);
CREATE TABLE fixes (
    id INTEGER NOT NULL, device_id VARCHAR NOT NULL,
    observed_at DATETIME NOT NULL, received_at DATETIME NOT NULL,
    latitude FLOAT, longitude FLOAT, altitude_m FLOAT, accuracy_m FLOAT,
    source VARCHAR NOT NULL, status VARCHAR NOT NULL,
    semantic_label VARCHAR, battery_pct INTEGER,
    PRIMARY KEY (id),
    CONSTRAINT uq_fix_device_observed_source UNIQUE (device_id, observed_at, source),
    FOREIGN KEY(device_id) REFERENCES devices (id)
);
CREATE INDEX ix_fix_device_observed ON fixes (device_id, observed_at);
CREATE INDEX ix_fix_observed ON fixes (observed_at);
INSERT INTO devices VALUES
    ('d1', 'Keys', 'tag', NULL, NULL, '2025-12-01 08:00:00.000000', '2025-12-31 08:00:00.000000');
INSERT INTO fixes VALUES
    (1, 'd1', '2025-12-31 09:00:00.000000', '2025-12-31 09:00:05.000000',
     52.5, 13.4, NULL, 12.0, 'own', 'last_known', NULL, 80);
"""


def _legacy_database(path: Path) -> None:
    con = sqlite3.connect(path)
    con.executescript(LEGACY_DDL)
    con.commit()
    con.close()


async def test_reads_and_writes_a_legacy_database(tmp_path: Path) -> None:
    path = tmp_path / "tracker.db"
    _legacy_database(path)
    now = datetime(2026, 1, 1, 12, tzinfo=UTC)
    async with (
        open_existing(f"sqlite:///{path}") as sessions,
        sessions() as session,
        session.begin(),
    ):
        (old,) = await queries.list_fixes(session, "d1")
        assert old.observed_at == datetime(2025, 12, 31, 9, tzinfo=UTC)
        assert old.latitude == 52.5
        (device,) = await queries.list_devices(session)
        assert device.first_seen_at == datetime(2025, 12, 1, 8, tzinfo=UTC)

        await queries.upsert_devices(
            session,
            [
                TrackedDevice(
                    id="d1", name="Keys 2", type="tag", first_seen_at=now, last_listed_at=now
                )
            ],
        )
        new = LocationFix(
            device_id="d1",
            observed_at=now,
            received_at=now,
            source="own",
            status="ok",
        )
        assert await queries.save_fixes(session, [new]) == 1
    async with open_existing(f"sqlite:///{path}") as sessions, sessions() as session:
        (device,) = await queries.list_devices(session)
        assert (device.name, device.first_seen_at.month) == ("Keys 2", 12)
        assert await queries.count_fixes(session) == {"d1": 2}


async def test_create_schema_leaves_existing_data_alone(tmp_path: Path) -> None:
    path = tmp_path / "tracker.db"
    _legacy_database(path)
    engine = create_engine(f"sqlite:///{path}")
    await create_schema(engine)
    async with create_session_factory(engine)() as session:
        assert await queries.count_fixes(session) == {"d1": 1}
    await engine.dispose()


async def test_open_existing_rejects_an_in_memory_database() -> None:
    with pytest.raises(DatabaseMissing, match="in-memory"):
        async with open_existing("sqlite://"):
            pass


async def test_open_existing_rejects_a_missing_database(tmp_path: Path) -> None:
    path = tmp_path / "data" / "tracker.db"
    with pytest.raises(DatabaseMissing, match=r"tracker\.db"):
        async with open_existing(f"sqlite:///{path}"):
            pass
    assert not path.parent.exists()
