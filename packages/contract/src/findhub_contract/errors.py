"""Exceptions raised by :class:`findhub_contract.client.GatewayClient`."""

from findhub_contract.models import Problem, ProblemCode


class GatewayError(Exception):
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
        self.code = code
        self.status = status
        self.title = title or code
        self.detail = detail
        super().__init__(f"{code}: {self.title}" + (f" ({detail})" if detail else ""))


class Unauthorized(GatewayError): ...


class DeviceNotFound(GatewayError): ...


class InvalidRequest(GatewayError): ...


class UpstreamError(GatewayError): ...


class AuthRequired(GatewayError): ...


class PushUnavailable(GatewayError): ...


class LocateTimeout(GatewayError): ...


class DecryptFailed(GatewayError): ...


class InternalError(GatewayError): ...


class GatewayUnreachable(GatewayError):
    """Transport error, client-side timeout, or a response that is not a problem body."""

    def __init__(self, title: str = "gateway unreachable", *, detail: str | None = None) -> None:
        super().__init__("unreachable", title=title, detail=detail)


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
    cls = _BY_CODE.get(p.code, GatewayError)
    return cls(p.code, status=p.status, title=p.title, detail=p.detail)
