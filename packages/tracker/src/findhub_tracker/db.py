"""SQLAlchemy Core schema and engine setup for the tracker database."""

import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import (
    Column,
    Dialect,
    Engine,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    UniqueConstraint,
    create_engine,
    event,
)
from sqlalchemy.engine import make_url
from sqlalchemy.pool import StaticPool
from sqlalchemy.types import DateTime, TypeDecorator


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


metadata = MetaData()

devices_table = Table(
    "devices",
    metadata,
    Column("id", String, primary_key=True),
    Column("name", String, nullable=False),
    Column("type", String, nullable=False),
    Column("manufacturer", String, nullable=True),
    Column("model", String, nullable=True),
    Column("first_seen_at", UtcDateTime, nullable=False),
    Column("last_listed_at", UtcDateTime, nullable=False),
)

fixes_table = Table(
    "fixes",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("device_id", String, ForeignKey("devices.id"), nullable=False),
    Column("observed_at", UtcDateTime, nullable=False),
    Column("received_at", UtcDateTime, nullable=False),
    Column("latitude", Float, nullable=True),
    Column("longitude", Float, nullable=True),
    Column("altitude_m", Float, nullable=True),
    Column("accuracy_m", Float, nullable=True),
    Column("source", String, nullable=False),
    Column("status", String, nullable=False),
    Column("semantic_label", String, nullable=True),
    Column("battery_pct", Integer, nullable=True),
    UniqueConstraint("device_id", "observed_at", "source", name="uq_fix_device_observed_source"),
    Index("ix_fix_device_observed", "device_id", "observed_at"),
    Index("ix_fix_observed", "observed_at"),
)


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

    metadata.create_all(engine)
    return engine
