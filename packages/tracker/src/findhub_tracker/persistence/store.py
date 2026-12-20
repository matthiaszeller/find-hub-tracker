"""Synchronous persistence API; the service calls it via ``asyncio.to_thread``."""

import dataclasses
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import Engine, RowMapping, Table, delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from findhub_tracker.domain.models import DeviceInfo, LocationFix
from findhub_tracker.persistence.database import devices_table, fixes_table, make_engine

_FIX_FIELDS = tuple(f.name for f in dataclasses.fields(LocationFix))
_DEVICE_FIELDS = tuple(f.name for f in dataclasses.fields(DeviceInfo))


def _to_fix(row: RowMapping) -> LocationFix:
    return LocationFix(**{k: row[k] for k in _FIX_FIELDS})


def _to_device(row: RowMapping) -> DeviceInfo:
    return DeviceInfo(**{k: row[k] for k in _DEVICE_FIELDS})


class Store:
    """Devices and location fixes."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @classmethod
    def from_url(cls, url: str) -> Store:
        """Build a store (and schema) for a database URL."""
        return cls(make_engine(url))

    def _insert(self, table: Table) -> Any:
        if self._engine.dialect.name == "postgresql":
            return pg_insert(table)
        return sqlite_insert(table)

    def upsert_devices(self, devices: Sequence[DeviceInfo]) -> None:
        """Insert new devices or refresh name/type/model and ``last_listed_at``."""
        with self._engine.begin() as conn:
            for d in devices:
                values = dataclasses.asdict(d)
                stmt = self._insert(devices_table).values(**values, first_seen_at=d.last_listed_at)
                stmt = stmt.on_conflict_do_update(
                    index_elements=["id"],
                    set_={k: v for k, v in values.items() if k != "id"},
                )
                conn.execute(stmt)

    def devices(self) -> list[DeviceInfo]:
        """All known devices, ordered by id."""
        with self._engine.connect() as conn:
            rows = conn.execute(select(devices_table).order_by(devices_table.c.id)).mappings()
            return [_to_device(r) for r in rows]

    def save_fixes(self, fixes: Sequence[LocationFix]) -> int:
        """Store fixes, ignoring duplicates of ``(device_id, observed_at, source)``.

        Within one batch, fixes with coordinates win over ones without.

        Returns:
            The number of rows actually inserted.
        """
        ordered = sorted(fixes, key=lambda f: not f.has_coordinates)  # stable
        inserted = 0
        with self._engine.begin() as conn:
            for f in ordered:
                stmt = (
                    self._insert(fixes_table)
                    .values(**dataclasses.asdict(f))
                    .on_conflict_do_nothing(index_elements=["device_id", "observed_at", "source"])
                )
                inserted += max(conn.execute(stmt).rowcount, 0)
        return inserted

    def last_fix(self, device_id: str, *, with_coordinates: bool = False) -> LocationFix | None:
        """Newest fix of a device by ``observed_at``, optionally only ones with coordinates."""
        c = fixes_table.c
        stmt = select(fixes_table).where(c.device_id == device_id)
        if with_coordinates:
            stmt = stmt.where(c.latitude.is_not(None), c.longitude.is_not(None))
        stmt = stmt.order_by(c.observed_at.desc(), c.id.desc()).limit(1)
        with self._engine.connect() as conn:
            row = conn.execute(stmt).mappings().first()
            return _to_fix(row) if row else None

    def history(
        self,
        device_id: str | None = None,
        *,
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int | None = None,
    ) -> list[LocationFix]:
        """Fixes newest first; ``since`` is inclusive, ``until`` exclusive."""
        c = fixes_table.c
        stmt = select(fixes_table)
        if device_id is not None:
            stmt = stmt.where(c.device_id == device_id)
        if since is not None:
            stmt = stmt.where(c.observed_at >= since)
        if until is not None:
            stmt = stmt.where(c.observed_at < until)
        stmt = stmt.order_by(c.observed_at.desc(), c.id.desc())
        if limit is not None:
            stmt = stmt.limit(limit)
        with self._engine.connect() as conn:
            return [_to_fix(r) for r in conn.execute(stmt).mappings()]

    def fix_counts(self) -> dict[str, int]:
        """Number of stored fixes per device id."""
        c = fixes_table.c
        with self._engine.connect() as conn:
            rows = conn.execute(select(c.device_id, func.count()).group_by(c.device_id)).all()
            return {d: int(n) for d, n in rows}

    def prune(self, older_than: datetime) -> int:
        """Delete fixes observed before ``older_than``; returns the number deleted."""
        with self._engine.begin() as conn:
            res = conn.execute(delete(fixes_table).where(fixes_table.c.observed_at < older_than))
            return max(res.rowcount, 0)
