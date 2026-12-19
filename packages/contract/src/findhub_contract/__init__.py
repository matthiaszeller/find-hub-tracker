"""Shared HTTP contract between the findhub gateway and the tracker.

The gateway (the only component that talks to Google Find Hub, GPL-3.0) and the
tracker (polling, history, notifications) communicate only over HTTP. This
package defines that contract and must never import the gateway or the tracker.

It provides:

- Wire models (``models``): pydantic models for the JSON bodies, with aware UTC datetimes
  and RFC 9457 problem bodies.
- Errors (``errors``): ``GatewayError`` and one subclass per problem code, plus
  ``GatewayUnreachable`` for transport failures.
- ``GatewayClient`` (``client``): a thin async httpx client for the gateway endpoints.

See docs/rewrite/repo-layout.md for the package layout.
"""

from importlib.metadata import version

from findhub_contract.client import DEFAULT_REQUEST_TIMEOUT_S, GatewayClient
from findhub_contract.errors import (
    UNREACHABLE_CODE,
    AuthRequired,
    DecryptFailed,
    DeviceNotFound,
    GatewayError,
    GatewayUnreachable,
    InternalError,
    InvalidRequest,
    LocateTimeout,
    PushUnavailable,
    Unauthorized,
    UpstreamError,
    error_from_problem,
)
from findhub_contract.models import (
    DEFAULT_LOCATE_TIMEOUT_S,
    MAX_LOCATE_TIMEOUT_S,
    MIN_LOCATE_TIMEOUT_S,
    PROBLEM_STATUS,
    PROBLEM_TYPE_BASE,
    AuthHealth,
    AuthState,
    Device,
    DeviceList,
    Health,
    HealthStatus,
    LocateRequest,
    LocateResult,
    LocationReport,
    Problem,
    ProblemCode,
    PushHealth,
    ReportSource,
    ReportStatus,
    UtcDateTime,
)

__version__ = version("findhub-contract")

__all__ = [
    "DEFAULT_LOCATE_TIMEOUT_S",
    "DEFAULT_REQUEST_TIMEOUT_S",
    "MAX_LOCATE_TIMEOUT_S",
    "MIN_LOCATE_TIMEOUT_S",
    "PROBLEM_STATUS",
    "PROBLEM_TYPE_BASE",
    "UNREACHABLE_CODE",
    "AuthHealth",
    "AuthRequired",
    "AuthState",
    "DecryptFailed",
    "Device",
    "DeviceList",
    "DeviceNotFound",
    "GatewayClient",
    "GatewayError",
    "GatewayUnreachable",
    "Health",
    "HealthStatus",
    "InternalError",
    "InvalidRequest",
    "LocateRequest",
    "LocateResult",
    "LocateTimeout",
    "LocationReport",
    "Problem",
    "ProblemCode",
    "PushHealth",
    "PushUnavailable",
    "ReportSource",
    "ReportStatus",
    "Unauthorized",
    "UpstreamError",
    "UtcDateTime",
    "error_from_problem",
]
