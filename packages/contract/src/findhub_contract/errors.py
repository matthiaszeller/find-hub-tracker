"""Exceptions raised by :class:`findhub_contract.client.GatewayClient`."""

from typing import Final

from findhub_contract.models import Problem, ProblemCode

UNREACHABLE_CODE: Final = "unreachable"


class GatewayError(Exception):
    """Base class for all errors raised by :class:`findhub_contract.client.GatewayClient`.

    Each subclass corresponds to one problem code from the gateway API. The
    tracker's health rules match on ``code``, so the string value matters.

    Attributes:
        code: Problem code, such as ``"device_not_found"`` or ``"unreachable"``.
        status: HTTP status of the response, or ``None`` for client-side errors.
        title: Short human-readable summary; defaults to ``code``.
        detail: Optional longer explanation.
    """

    code: str
    status: int | None
    title: str
    detail: str | None

    def __init__(
        self,
        code: str,
        *,
        status: int | None = None,
        title: str | None = None,
        detail: str | None = None,
    ) -> None:
        """Create an error with a problem code and optional details.

        Args:
            code: Problem code; also used as the message if ``title`` is not given.
            status: HTTP status of the response, if there was one.
            title: Short human-readable summary. Defaults to ``code``.
            detail: Optional longer explanation.
        """
        self.code = code
        self.status = status
        self.title = title or code
        self.detail = detail
        super().__init__(f"{code}: {self.title}" + (f" ({detail})" if detail else ""))


class Unauthorized(GatewayError):
    """``unauthorized`` (401): missing or wrong bearer token."""


class DeviceNotFound(GatewayError):
    """``device_not_found`` (404): the requested device is not known to the gateway."""


class InvalidRequest(GatewayError):
    """``invalid_request`` (422): the request parameters or body are invalid."""


class UpstreamError(GatewayError):
    """``upstream_error`` (502): the upstream Google Find Hub service failed."""


class AuthRequired(GatewayError):
    """``auth_required`` (503): the gateway has no usable Google credentials."""


class PushUnavailable(GatewayError):
    """``push_unavailable`` (503): the gateway's push channel is not available."""


class LocateTimeout(GatewayError):
    """``locate_timeout`` (504): the gateway's locate wait expired before a fix arrived."""


class DecryptFailed(GatewayError):
    """``decrypt_failed`` (500): location data could not be decrypted."""


class InternalError(GatewayError):
    """``internal_error`` (500): unexpected failure inside the gateway."""


class GatewayUnreachable(GatewayError):
    """Transport error, client-side timeout, or a response that is not a problem body.

    Raised client-side only; the gateway never sends this code.
    """

    def __init__(self, title: str = "gateway unreachable", *, detail: str | None = None) -> None:
        """Create an unreachable error.

        Args:
            title: Short human-readable summary.
            detail: Optional longer explanation, such as the transport error text.
        """
        super().__init__(UNREACHABLE_CODE, title=title, detail=detail)


_BY_CODE: dict[str, type[GatewayError]] = {
    ProblemCode.UNAUTHORIZED: Unauthorized,
    ProblemCode.DEVICE_NOT_FOUND: DeviceNotFound,
    ProblemCode.INVALID_REQUEST: InvalidRequest,
    ProblemCode.UPSTREAM_ERROR: UpstreamError,
    ProblemCode.AUTH_REQUIRED: AuthRequired,
    ProblemCode.PUSH_UNAVAILABLE: PushUnavailable,
    ProblemCode.LOCATE_TIMEOUT: LocateTimeout,
    ProblemCode.DECRYPT_FAILED: DecryptFailed,
    ProblemCode.INTERNAL_ERROR: InternalError,
}


def error_from_problem(p: Problem) -> GatewayError:
    """Convert a gateway problem body into the matching client exception.

    Args:
        p: The parsed problem body.

    Returns:
        The ``GatewayError`` subclass for ``p.code``, or a plain ``GatewayError`` if the code
        is not known to this package.
    """
    cls = _BY_CODE.get(p.code, GatewayError)
    return cls(p.code, status=p.status, title=p.title, detail=p.detail)
