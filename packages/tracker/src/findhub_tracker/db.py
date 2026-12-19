"""SQLModel schema and engine setup for the tracker database."""

import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import Dialect, Engine, Index, UniqueConstraint, event
from sqlalchemy.engine import make_url
from sqlalchemy.pool import StaticPool
from sqlalchemy.types import DateTime, TypeDecorator
from sqlmodel import Field, SQLModel, create_engine


class UtcDateTime(TypeDecorator[datetime]):
    """Stores naive UTC, returns aware UTC, and rejects naive input."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("naive datetime not allowed; pass an aware datetime")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=UTC)


class DeviceRow(SQLModel, table=True):
    """A device as last listed by the gateway."""

    __tablename__ = "devices"

    id: str = Field(primary_key=True)
    name: str
    type: str
    manufacturer: str | None = None
    model: str | None = None
    first_seen_at: datetime = Field(sa_type=UtcDateTime)
    last_listed_at: datetime = Field(sa_type=UtcDateTime)


class FixRow(SQLModel, table=True):
    """One stored location observation."""

    __tablename__ = "fixes"
    __table_args__ = (
        UniqueConstraint(
            "device_id", "observed_at", "source", name="uq_fix_device_observed_source"
        ),
        Index("ix_fix_device_observed", "device_id", "observed_at"),
        Index("ix_fix_observed", "observed_at"),
    )

    id: int | None = Field(default=None, primary_key=True)
    device_id: str = Field(foreign_key="devices.id")
    observed_at: datetime = Field(sa_type=UtcDateTime)
    received_at: datetime = Field(sa_type=UtcDateTime)
    latitude: float | None = None
    longitude: float | None = None
    altitude_m: float | None = None
    accuracy_m: float | None = None
    source: str
    status: str
    semantic_label: str | None = None
    battery_pct: int | None = None


def make_engine(url: str) -> Engine:
    """Create an engine for ``url`` and ensure the schema exists.

    For SQLite: allows cross-thread use, enables WAL and foreign keys, and creates the parent
    directory of file databases. In-memory databases share one connection (``StaticPool``).

    Args:
        url: A SQLAlchemy database URL.

    Returns:
        A ready engine with all tables created.
    """
    parsed = make_url(url)
    kwargs: dict[str, Any] = {}
    if parsed.get_backend_name() == "sqlite":
        kwargs["connect_args"] = {"check_same_thread": False}
        if parsed.database in (None, "", ":memory:"):
            kwargs["poolclass"] = StaticPool
        else:
            Path(parsed.database).parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(url, **kwargs)
    if parsed.get_backend_name() == "sqlite":

        @event.listens_for(engine, "connect")
        def _pragmas(dbapi_conn: sqlite3.Connection, _record: object) -> None:
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()

    SQLModel.metadata.create_all(engine)
    return engine
