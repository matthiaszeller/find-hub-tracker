"""Wire models of the gateway API (see docs/rewrite/gateway-api.md).

The gateway serialises these models into its HTTP responses and the tracker
parses them back. All models are pydantic, frozen, and ignore unknown fields,
so newer gateways can add fields without breaking older trackers. Datetimes
are aware UTC (see ``UtcDateTime``). Errors use RFC 9457 problem bodies
(``Problem``); ``PROBLEM_STATUS`` maps each ``ProblemCode`` to its HTTP status.
"""

from collections.abc import Mapping
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Final, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, PlainSerializer

DEFAULT_LOCATE_TIMEOUT_S: Final = 65
MIN_LOCATE_TIMEOUT_S: Final = 5
MAX_LOCATE_TIMEOUT_S: Final = 120


def _require_aware_to_utc(value: datetime) -> datetime:
    """Reject naive datetimes and convert aware ones to UTC.

    Args:
        value: The datetime to validate.

    Returns:
        The same instant expressed in UTC.

    Raises:
        ValueError: If ``value`` has no timezone offset.
    """
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("naive datetime is not allowed; use an aware datetime")
    return value.astimezone(UTC)


def _iso_z(value: datetime) -> str:
    """Format an aware datetime as a UTC ISO 8601 string ending in ``Z``.

    Args:
        value: An aware datetime.

    Returns:
        The instant as ``"YYYY-MM-DDTHH:MM:SSZ"``.
    """
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# Aware datetime: validated to be timezone-aware, normalised to UTC, and serialised
# as "YYYY-MM-DDTHH:MM:SSZ". Naive datetimes are rejected.
type UtcDateTime = Annotated[
    datetime,
    AfterValidator(_require_aware_to_utc),
    PlainSerializer(_iso_z, return_type=str),
]


class _OpenEnum(StrEnum):
    """Base for wire enums: unknown values parse to ``UNKNOWN`` instead of failing.

    This lets newer gateways send new enum values without breaking older trackers.
    """

    @classmethod
    def _missing_(cls, value: object) -> Self:
        """Map any value not defined on the enum to its ``unknown`` member."""
        return cls("unknown")


class HealthStatus(_OpenEnum):
    """Overall gateway health reported by ``GET /health``. Unknown values parse to ``unknown``."""

    OK = "ok"
    DEGRADED = "degraded"
    DOWN = "down"
    UNKNOWN = "unknown"


class AuthState(_OpenEnum):
    """State of the gateway's Google credentials. Unknown values parse to ``unknown``."""

    OK = "ok"
    MISSING = "missing"
    INCOMPLETE = "incomplete"
    REVOKED = "revoked"
    UNKNOWN = "unknown"


class ReportSource(_OpenEnum):
    """Where a location report came from. Unknown values parse to ``unknown``."""

    OWN = "own"
    NETWORK = "network"
    UNKNOWN = "unknown"


class ReportStatus(_OpenEnum):
    """Kind of location report, such as last known or crowdsourced.

    Unknown values parse to ``unknown``.
    """

    LAST_KNOWN = "last_known"
    CROWDSOURCED = "crowdsourced"
    AGGREGATED = "aggregated"
    SEMANTIC = "semantic"
    UNKNOWN = "unknown"


class ProblemCode(StrEnum):
    """Stable machine-readable error codes carried in ``Problem.code``.

    Each code has a fixed HTTP status in ``PROBLEM_STATUS``.
    """

    UNAUTHORIZED = "unauthorized"
    DEVICE_NOT_FOUND = "device_not_found"
    INVALID_REQUEST = "invalid_request"
    UPSTREAM_ERROR = "upstream_error"
    AUTH_REQUIRED = "auth_required"
    PUSH_UNAVAILABLE = "push_unavailable"
    LOCATE_TIMEOUT = "locate_timeout"
    DECRYPT_FAILED = "decrypt_failed"
    INTERNAL_ERROR = "internal_error"


# HTTP status for each problem code.
PROBLEM_STATUS: Final[Mapping[ProblemCode, int]] = {
    ProblemCode.UNAUTHORIZED: 401,
    ProblemCode.DEVICE_NOT_FOUND: 404,
    ProblemCode.INVALID_REQUEST: 422,
    ProblemCode.UPSTREAM_ERROR: 502,
    ProblemCode.AUTH_REQUIRED: 503,
    ProblemCode.PUSH_UNAVAILABLE: 503,
    ProblemCode.LOCATE_TIMEOUT: 504,
    ProblemCode.DECRYPT_FAILED: 500,
    ProblemCode.INTERNAL_ERROR: 500,
}
# Base of the RFC 9457 problem ``type`` URI; the problem code is appended to it.
PROBLEM_TYPE_BASE: Final = "https://findhub.local/problems/"


class _Model(BaseModel):
    """Base for wire models: frozen, and unknown fields are ignored on parse."""

    model_config = ConfigDict(extra="ignore", frozen=True)


class Device(_Model):
    """A Find Hub device as listed by ``GET /devices``.

    Attributes:
        id: Gateway-side device identifier, used in locate URLs.
        name: Human-readable device name.
        type: Device kind; ``"unknown"`` when the gateway does not know it.
        manufacturer: Manufacturer name, if known.
        model: Model name, if known.
        image_url: URL of a device picture, if any.
        paired_at: When the device was paired, as aware UTC.
    """

    id: str
    name: str
    type: str = "unknown"
    manufacturer: str | None = None
    model: str | None = None
    image_url: str | None = None
    paired_at: UtcDateTime | None = None


class DeviceList(_Model):
    """Response body of ``GET /devices``.

    Attributes:
        devices: The devices known to the gateway.
    """

    devices: list[Device]


class LocateRequest(_Model):
    """Body of ``POST /devices/{device_id}/locate``.

    Attributes:
        timeout_s: Seconds the gateway waits for a location fix. Defaults to 65 and must be
            between 5 and 120.
    """

    timeout_s: int = Field(
        default=DEFAULT_LOCATE_TIMEOUT_S, ge=MIN_LOCATE_TIMEOUT_S, le=MAX_LOCATE_TIMEOUT_S
    )


class LocationReport(_Model):
    """One location fix for a device.

    Attributes:
        observed_at: When the location was observed, as aware UTC.
        latitude: Latitude in degrees, or ``None`` if unavailable.
        longitude: Longitude in degrees, or ``None`` if unavailable.
        altitude_m: Altitude in metres, if known.
        accuracy_m: Accuracy radius in metres, if known.
        source: Where the report came from.
        status: Kind of report.
        semantic_label: Human-readable place label, if any.
        battery_pct: Device battery level from 0 to 100, if reported.
    """

    observed_at: UtcDateTime
    latitude: float | None
    longitude: float | None
    altitude_m: float | None = None
    accuracy_m: float | None = None
    source: ReportSource
    status: ReportStatus
    semantic_label: str | None = None
    battery_pct: int | None = Field(default=None, ge=0, le=100)


class LocateResult(_Model):
    """Response body of a successful locate request.

    Attributes:
        device_id: The device that was located.
        requested_at: When the locate request started, as aware UTC.
        completed_at: When the locate request finished, as aware UTC.
        reports: Location reports, newest first.
    """

    device_id: str
    requested_at: UtcDateTime
    completed_at: UtcDateTime
    reports: list[LocationReport]  # newest first


class AuthHealth(_Model):
    """Credential state section of the health body.

    Attributes:
        state: Current state of the Google credentials.
    """

    state: AuthState


class PushHealth(_Model):
    """Push-channel section of the health body.

    Attributes:
        connected: Whether the push channel is currently connected.
        last_message_at: When the last push message arrived, as aware UTC, if any.
        restarts: How many times the push channel has been restarted.
    """

    connected: bool
    last_message_at: UtcDateTime | None = None
    restarts: int = 0


class Health(_Model):
    """Response body of ``GET /health``.

    Attributes:
        status: Overall health.
        version: Gateway version string.
        auth: Credential state.
        push: Push-channel state.
    """

    status: HealthStatus
    version: str
    auth: AuthHealth
    push: PushHealth


class Problem(_Model):
    """RFC 9457 problem+json body returned by the gateway on errors.

    Attributes:
        type: Problem type URI, ``PROBLEM_TYPE_BASE`` plus the code.
        title: Short human-readable summary.
        status: HTTP status code of the response.
        code: Machine-readable problem code (a ``ProblemCode`` value).
        detail: Optional longer explanation.
    """

    type: str
    title: str
    status: int
    code: str
    detail: str | None = None
