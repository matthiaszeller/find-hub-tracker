"""Gateway-side problem errors and their RFC 9457 responses."""

from fastapi.responses import JSONResponse
from findhub_contract import PROBLEM_STATUS, PROBLEM_TYPE_BASE, Problem, ProblemCode

PROBLEM_MEDIA_TYPE = "application/problem+json"

AUTH_REQUIRED_DETAIL = "Run findhub-auth on the host, then restart the gateway"

_DEFAULT_TITLES: dict[ProblemCode, str] = {
    ProblemCode.UNAUTHORIZED: "Missing or invalid bearer token",
    ProblemCode.DEVICE_NOT_FOUND: "Unknown device",
    ProblemCode.INVALID_REQUEST: "Invalid request",
    ProblemCode.UPSTREAM_ERROR: "Google returned an error",
    ProblemCode.AUTH_REQUIRED: "Google credentials need attention",
    ProblemCode.PUSH_UNAVAILABLE: "Push listener unavailable",
    ProblemCode.LOCATE_TIMEOUT: "No location reply in time",
    ProblemCode.DECRYPT_FAILED: "Could not decrypt the reply",
    ProblemCode.INTERNAL_ERROR: "Internal error",
}


class ProblemError(Exception):
    """An error that maps to one problem code of the API."""

    def __init__(self, code: ProblemCode, detail: str | None = None, *, title: str | None = None):
        super().__init__(detail or code.value)
        self.code = code
        self.detail = detail
        self.title = title or _DEFAULT_TITLES[code]


def problem_response(err: ProblemError) -> JSONResponse:
    """Render ``err`` as an ``application/problem+json`` response."""
    status = PROBLEM_STATUS[err.code]
    body = Problem(
        type=PROBLEM_TYPE_BASE + err.code.value,
        title=err.title,
        status=status,
        code=err.code.value,
        detail=err.detail,
    )
    headers = {"WWW-Authenticate": "Bearer"} if err.code is ProblemCode.UNAUTHORIZED else None
    return JSONResponse(
        body.model_dump(mode="json"),
        status_code=status,
        media_type=PROBLEM_MEDIA_TYPE,
        headers=headers,
    )
