"""Tracker domain objects: devices and location fixes, which are also the database tables."""

from datetime import UTC, datetime
from typing import Self

from findhub_contract import Device, LocationReport
from sqlalchemy import Dialect, Index, UniqueConstraint
from sqlalchemy.types import DateTime, TypeDecorator
from sqlmodel import Field, SQLModel


class AwareUtcDateTime(TypeDecorator[datetime]):
    """Stores naive UTC (all SQLite keeps), returns aware UTC, and rejects naive input."""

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


class TrackedDevice(SQLModel, table=True):
    """A device as last listed by the gateway."""

    __tablename__ = "devices"

    id: str = Field(primary_key=True)
    name: str
    type: str
    manufacturer: str | None = None
    model: str | None = None
    first_seen_at: datetime = Field(sa_type=AwareUtcDateTime)
    last_listed_at: datetime = Field(sa_type=AwareUtcDateTime)

    @classmethod
    def from_listing(cls, device: Device, *, listed_at: datetime) -> Self:
        """Build the device as seen in a gateway listing made at ``listed_at`` (aware UTC)."""
        return cls(
            id=device.id,
            name=device.name,
            type=device.type,
            manufacturer=device.manufacturer,
            model=device.model,
            first_seen_at=listed_at,
            last_listed_at=listed_at,
        )


class LocationFix(SQLModel, table=True):
    """One location observation of a device, as stored by the tracker."""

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
    observed_at: datetime = Field(sa_type=AwareUtcDateTime)
    received_at: datetime = Field(sa_type=AwareUtcDateTime)
    latitude: float | None = None
    longitude: float | None = None
    altitude_m: float | None = None
    accuracy_m: float | None = None
    source: str
    status: str
    semantic_label: str | None = None
    battery_pct: int | None = None

    @classmethod
    def from_report(cls, report: LocationReport, *, device_id: str, received_at: datetime) -> Self:
        """Build a fix from a gateway report received at ``received_at`` (aware UTC).

        Enum fields are stored as their string values.
        """
        return cls(
            device_id=device_id,
            observed_at=report.observed_at,
            received_at=received_at,
            latitude=report.latitude,
            longitude=report.longitude,
            altitude_m=report.altitude_m,
            accuracy_m=report.accuracy_m,
            source=report.source.value,
            status=report.status.value,
            semantic_label=report.semantic_label,
            battery_pct=report.battery_pct,
        )

    @property
    def has_coordinates(self) -> bool:
        """Whether both latitude and longitude are known."""
        return self.latitude is not None and self.longitude is not None
