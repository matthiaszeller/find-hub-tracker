"""Synchronous persistence API; the service calls it via ``asyncio.to_thread``."""

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import Engine, delete, func
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlmodel import Session, col, select

from findhub_tracker.db import DeviceRow, FixRow, make_engine
from findhub_tracker.domain import DeviceInfo, LocationFix


def _to_fix(r: FixRow) -> LocationFix:
    return LocationFix(
        device_id=r.device_id,
        observed_at=r.observed_at,
        received_at=r.received_at,
        latitude=r.latitude,
        longitude=r.longitude,
        altitude_m=r.altitude_m,
        accuracy_m=r.accuracy_m,
        source=r.source,
        status=r.status,
        semantic_label=r.semantic_label,
        battery_pct=r.battery_pct,
    )


class Store:
    """Devices and location fixes."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @classmethod
    def from_url(cls, url: str) -> Store:
        """Build a store (and schema) for a database URL."""
        return cls(make_engine(url))

    def _insert(self, table: Any) -> Any:
        if self._engine.dialect.name == "postgresql":
            return pg_insert(table)
        return sqlite_insert(table)

    def upsert_devices(self, devices: Sequence[DeviceInfo]) -> None:
        """Insert new devices or refresh name/type/model and ``last_listed_at``."""
        with Session(self._engine) as s:
            for d in devices:
                row = s.get(DeviceRow, d.id)
                if row is None:
                    s.add(
                        DeviceRow(
                            id=d.id,
                            name=d.name,
                            type=d.type,
                            manufacturer=d.manufacturer,
                            model=d.model,
                            first_seen_at=d.last_listed_at,
                            last_listed_at=d.last_listed_at,
                        )
                    )
                else:
                    row.name = d.name
                    row.type = d.type
                    row.manufacturer = d.manufacturer
                    row.model = d.model
                    row.last_listed_at = d.last_listed_at
                    s.add(row)
            s.commit()

    def devices(self) -> list[DeviceInfo]:
        """All known devices, ordered by id."""
        with Session(self._engine) as s:
            rows = s.exec(select(DeviceRow).order_by(col(DeviceRow.id))).all()
            return [
                DeviceInfo(r.id, r.name, r.type, r.manufacturer, r.model, r.last_listed_at)
                for r in rows
            ]

    def save_fixes(self, fixes: Sequence[LocationFix]) -> int:
        """Store fixes, ignoring duplicates of ``(device_id, observed_at, source)``.

        Within one batch, fixes with coordinates win over ones without.

        Returns:
            The number of rows actually inserted.
        """
        ordered = sorted(fixes, key=lambda f: not f.has_coordinates)  # stable
        inserted = 0
        with Session(self._engine) as s:
            for f in ordered:
                stmt = (
                    self._insert(FixRow.__table__)  # type: ignore[attr-defined]
                    .values(
                        device_id=f.device_id,
                        observed_at=f.observed_at,
                        received_at=f.received_at,
                        latitude=f.latitude,
                        longitude=f.longitude,
                        altitude_m=f.altitude_m,
                        accuracy_m=f.accuracy_m,
                        source=f.source,
                        status=f.status,
                        semantic_label=f.semantic_label,
                        battery_pct=f.battery_pct,
                    )
                    .on_conflict_do_nothing(index_elements=["device_id", "observed_at", "source"])
                )
                inserted += max(s.execute(stmt).rowcount, 0)  # type: ignore[attr-defined]
            s.commit()
        return inserted

    def last_fix(self, device_id: str, *, with_coordinates: bool = False) -> LocationFix | None:
        """Newest fix of a device by ``observed_at``, optionally only ones with coordinates."""
        stmt = select(FixRow).where(FixRow.device_id == device_id)
        if with_coordinates:
            stmt = stmt.where(col(FixRow.latitude).is_not(None), col(FixRow.longitude).is_not(None))
        stmt = stmt.order_by(col(FixRow.observed_at).desc(), col(FixRow.id).desc()).limit(1)
        with Session(self._engine) as s:
            row = s.exec(stmt).first()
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
        stmt = select(FixRow)
        if device_id is not None:
            stmt = stmt.where(FixRow.device_id == device_id)
        if since is not None:
            stmt = stmt.where(FixRow.observed_at >= since)
        if until is not None:
            stmt = stmt.where(FixRow.observed_at < until)
        stmt = stmt.order_by(col(FixRow.observed_at).desc(), col(FixRow.id).desc())
        if limit is not None:
            stmt = stmt.limit(limit)
        with Session(self._engine) as s:
            return [_to_fix(r) for r in s.exec(stmt).all()]

    def fix_counts(self) -> dict[str, int]:
        """Number of stored fixes per device id."""
        with Session(self._engine) as s:
            rows = s.exec(
                select(FixRow.device_id, func.count()).group_by(col(FixRow.device_id))
            ).all()
            return {d: int(n) for d, n in rows}

    def prune(self, older_than: datetime) -> int:
        """Delete fixes observed before ``older_than``; returns the number deleted."""
        with Session(self._engine) as s:
            res = s.execute(delete(FixRow).where(col(FixRow.observed_at) < older_than))
            s.commit()
            return max(res.rowcount, 0)  # type: ignore[attr-defined]
