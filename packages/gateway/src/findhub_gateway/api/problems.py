"""Rendering a ``ProblemError`` as an RFC 9457 response."""

from fastapi.responses import JSONResponse
from findhub_contract import PROBLEM_STATUS, PROBLEM_TYPE_BASE, Problem, ProblemCode

from findhub_gateway.errors import ProblemError

PROBLEM_MEDIA_TYPE = "application/problem+json"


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
