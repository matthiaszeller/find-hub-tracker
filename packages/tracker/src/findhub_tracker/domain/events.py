"""Domain events raised by the health rules and movement detection."""

from dataclasses import dataclass
from datetime import datetime

from findhub_tracker.domain.models import LocationFix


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
class GatewayAuthRequired:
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
    | GatewayAuthRequired
    | AuthRestored
    | GatewayDown
    | GatewayRecovered
    | LocateFailing
    | LocateRecovered
)
