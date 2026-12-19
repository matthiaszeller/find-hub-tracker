"""Tracker domain types: fixes, devices and events. Pure data, no I/O."""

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


@dataclass(frozen=True, slots=True)
class Moved:
    """A device moved further than the threshold and its accuracy."""

    at: datetime
    device_id: str
    device_name: str
    previous: LocationFix
    current: LocationFix
    distance_m: float


@dataclass(frozen=True, slots=True)
class AuthRequired:
    """The gateway's Google credentials need attention."""

    at: datetime
    state: str


@dataclass(frozen=True, slots=True)
class AuthRestored:
    """The gateway's Google credentials work again."""

    at: datetime


@dataclass(frozen=True, slots=True)
class GatewayDown:
    """The gateway has been unhealthy for several cycles in a row."""

    at: datetime
    reason: str


@dataclass(frozen=True, slots=True)
class GatewayRecovered:
    """The gateway is healthy again after a ``GatewayDown``."""

    at: datetime
    down_since: datetime


@dataclass(frozen=True, slots=True)
class LocateFailing:
    """Locating a device keeps failing."""

    at: datetime
    device_id: str
    device_name: str
    code: str
    consecutive: int


@dataclass(frozen=True, slots=True)
class LocateRecovered:
    """Locating a device works again after a ``LocateFailing``."""

    at: datetime
    device_id: str
    device_name: str


type DomainEvent = (
    Moved
    | AuthRequired
    | AuthRestored
    | GatewayDown
    | GatewayRecovered
    | LocateFailing
    | LocateRecovered
)
