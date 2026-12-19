"""Wire models of the gateway API (see docs/rewrite/gateway-api.md)."""

from collections.abc import Mapping
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Final, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, PlainSerializer


def _require_aware_to_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("naive datetime is not allowed; use an aware datetime")
    return value.astimezone(UTC)


def _iso_z(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


type UtcDateTime = Annotated[
    datetime,
    AfterValidator(_require_aware_to_utc),
    PlainSerializer(_iso_z, return_type=str),
]


class _OpenEnum(StrEnum):
    """Enum whose unknown values parse to ``UNKNOWN`` instead of failing."""

    @classmethod
    def _missing_(cls, value: object) -> Self:
        return cls("unknown")


class HealthStatus(_OpenEnum):
    OK = "ok"
    DEGRADED = "degraded"
    DOWN = "down"
    UNKNOWN = "unknown"


class AuthState(_OpenEnum):
    OK = "ok"
    MISSING = "missing"
    INCOMPLETE = "incomplete"
    REVOKED = "revoked"
    UNKNOWN = "unknown"


class ReportSource(_OpenEnum):
    OWN = "own"
    NETWORK = "network"
    UNKNOWN = "unknown"


class ReportStatus(_OpenEnum):
    LAST_KNOWN = "last_known"
    CROWDSOURCED = "crowdsourced"
    AGGREGATED = "aggregated"
    SEMANTIC = "semantic"
    UNKNOWN = "unknown"


class ProblemCode(StrEnum):
    UNAUTHORIZED = "unauthorized"
    DEVICE_NOT_FOUND = "device_not_found"
    INVALID_REQUEST = "invalid_request"
    UPSTREAM_ERROR = "upstream_error"
    AUTH_REQUIRED = "auth_required"
    PUSH_UNAVAILABLE = "push_unavailable"
    LOCATE_TIMEOUT = "locate_timeout"
    DECRYPT_FAILED = "decrypt_failed"
    INTERNAL_ERROR = "internal_error"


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
PROBLEM_TYPE_BASE: Final = "https://findhub.local/problems/"


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class Device(_Model):
    id: str
    name: str
    type: str = "unknown"
    manufacturer: str | None = None
    model: str | None = None
    image_url: str | None = None
    paired_at: UtcDateTime | None = None


class DeviceList(_Model):
    devices: list[Device]


class LocateRequest(_Model):
    timeout_s: int = Field(default=65, ge=5, le=120)


class LocationReport(_Model):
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
    device_id: str
    requested_at: UtcDateTime
    completed_at: UtcDateTime
    reports: list[LocationReport]  # newest first


class AuthHealth(_Model):
    state: AuthState


class PushHealth(_Model):
    connected: bool
    last_message_at: UtcDateTime | None = None
    restarts: int = 0


class Health(_Model):
    status: HealthStatus
    version: str
    auth: AuthHealth
    push: PushHealth


class Problem(_Model):
    type: str
    title: str
    status: int
    code: str
    detail: str | None = None
