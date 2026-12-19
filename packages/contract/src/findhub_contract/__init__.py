"""findhub-contract. See docs/rewrite/repo-layout.md."""

from importlib.metadata import version

from findhub_contract.client import GatewayClient
from findhub_contract.errors import (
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
    "PROBLEM_STATUS",
    "PROBLEM_TYPE_BASE",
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
