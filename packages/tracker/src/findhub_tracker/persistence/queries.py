"""Database queries. Each takes a session; the caller owns the transaction."""

from collections.abc import Sequence
from datetime import datetime

from sqlalchemy.dialects.sqlite import insert
from sqlmodel import col, delete, func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from findhub_tracker.domain.models import LocationFix, TrackedDevice


async def upsert_devices(session: AsyncSession, devices: Sequence[TrackedDevice]) -> None:
    """Insert new devices or refresh name, type, model and ``last_listed_at``."""
    for device in devices:
        values = device.model_dump()
        stmt = insert(TrackedDevice).values(**values)
        refreshed = {k: v for k, v in values.items() if k not in ("id", "first_seen_at")}
        await session.exec(stmt.on_conflict_do_update(index_elements=["id"], set_=refreshed))


async def list_devices(session: AsyncSession) -> list[TrackedDevice]:
    """All known devices, ordered by id."""
    result = await session.exec(select(TrackedDevice).order_by(col(TrackedDevice.id)))
    return list(result)


async def save_fixes(session: AsyncSession, fixes: Sequence[LocationFix]) -> int:
    """Store fixes, ignoring duplicates of ``(device_id, observed_at, source)``.

    Within one batch, fixes with coordinates win over ones without.

    Returns:
        The number of rows actually inserted.
    """
    inserted = 0
    for fix in sorted(fixes, key=lambda f: not f.has_coordinates):  # stable
        stmt = (
            insert(LocationFix)
            .values(**fix.model_dump(exclude={"id"}))
            .on_conflict_do_nothing(index_elements=["device_id", "observed_at", "source"])
        )
        inserted += max((await session.exec(stmt)).rowcount, 0)
    return inserted


async def find_last_fix(
    session: AsyncSession, device_id: str, *, with_coordinates: bool = False
) -> LocationFix | None:
    """Newest fix of a device by ``observed_at``, optionally only ones with coordinates."""
    stmt = select(LocationFix).where(LocationFix.device_id == device_id)
    if with_coordinates:
        stmt = stmt.where(col(LocationFix.latitude).is_not(None))
        stmt = stmt.where(col(LocationFix.longitude).is_not(None))
    stmt = stmt.order_by(col(LocationFix.observed_at).desc(), col(LocationFix.id).desc())
    return (await session.exec(stmt.limit(1))).first()


async def list_fixes(
    session: AsyncSession,
    device_id: str | None = None,
    *,
    since: datetime | None = None,
    until: datetime | None = None,
    limit: int | None = None,
) -> list[LocationFix]:
    """Fixes newest first; ``since`` is inclusive, ``until`` exclusive."""
    stmt = select(LocationFix)
    if device_id is not None:
        stmt = stmt.where(LocationFix.device_id == device_id)
    if since is not None:
        stmt = stmt.where(LocationFix.observed_at >= since)
    if until is not None:
        stmt = stmt.where(LocationFix.observed_at < until)
    stmt = stmt.order_by(col(LocationFix.observed_at).desc(), col(LocationFix.id).desc())
    if limit is not None:
        stmt = stmt.limit(limit)
    return list(await session.exec(stmt))


async def count_fixes(session: AsyncSession) -> dict[str, int]:
    """Number of stored fixes per device id."""
    stmt = select(LocationFix.device_id, func.count()).group_by(LocationFix.device_id)
    return {device_id: n for device_id, n in await session.exec(stmt)}


async def prune_fixes(session: AsyncSession, older_than: datetime) -> int:
    """Delete fixes observed before ``older_than``; returns the number deleted."""
    stmt = delete(LocationFix).where(LocationFix.observed_at < older_than)  # type: ignore[arg-type]
    # (ignore: SQLModel's typing of ``col`` comparisons does not fit ``Delete.where``)
    result = await session.exec(stmt)
    return max(result.rowcount, 0)
