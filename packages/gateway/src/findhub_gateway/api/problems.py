"""Rendering a ``ProblemError`` as an RFC 9457 response."""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from findhub_contract import PROBLEM_STATUS, PROBLEM_TYPE_BASE, Problem, ProblemCode

from findhub_gateway.errors import ProblemError

log = logging.getLogger(__name__)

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


def register_problem_handlers(app: FastAPI) -> None:
    """Render ``ProblemError``, request validation failures and anything else as problems."""

    @app.exception_handler(ProblemError)
    async def _problem_error(_: Request, exc: ProblemError) -> JSONResponse:
        return problem_response(exc)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        detail = "; ".join(
            f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()
        )
        return problem_response(ProblemError(ProblemCode.INVALID_REQUEST, detail))

    @app.exception_handler(Exception)
    async def _unexpected(_: Request, exc: Exception) -> JSONResponse:
        log.error("unhandled error", exc_info=exc)
        return problem_response(ProblemError(ProblemCode.INTERNAL_ERROR))
