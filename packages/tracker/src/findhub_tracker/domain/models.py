"""Tracker domain types: fixes and devices. Pure data, no I/O."""

from dataclasses import dataclass
from datetime import datetime

from findhub_contract import LocationReport


@dataclass(frozen=True, slots=True)
class LocationFix:
    """One location observation of a device, as stored by the tracker."""

    device_id: str
    observed_at: datetime
    received_at: datetime
    latitude: float | None
    longitude: float | None
    altitude_m: float | None
    accuracy_m: float | None
    source: str
    status: str
    semantic_label: str | None
    battery_pct: int | None

    @property
    def has_coordinates(self) -> bool:
        """Whether both latitude and longitude are known."""
        return self.latitude is not None and self.longitude is not None


@dataclass(frozen=True, slots=True)
class DeviceInfo:
    """A device as last listed by the gateway."""

    id: str
    name: str
    type: str
    manufacturer: str | None
    model: str | None
    last_listed_at: datetime


def fix_from_report(device_id: str, r: LocationReport, received_at: datetime) -> LocationFix:
    """Build a ``LocationFix`` from a gateway ``LocationReport``.

    Args:
        device_id: The device the report belongs to.
        r: The report from the gateway.
        received_at: When the tracker received it (aware UTC).

    Returns:
        The equivalent fix; enum fields are stored as their string values.
    """
    return LocationFix(
        device_id=device_id,
        observed_at=r.observed_at,
        received_at=received_at,
        latitude=r.latitude,
        longitude=r.longitude,
        altitude_m=r.altitude_m,
        accuracy_m=r.accuracy_m,
        source=r.source.value,
        status=r.status.value,
        semantic_label=r.semantic_label,
        battery_pct=r.battery_pct,
    )
