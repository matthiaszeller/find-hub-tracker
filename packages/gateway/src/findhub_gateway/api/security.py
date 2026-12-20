"""Bearer-token check for the private routes."""

import secrets
from typing import Annotated

from fastapi import Header, Request
from findhub_contract import ProblemCode

from findhub_gateway.errors import ProblemError


async def require_token(
    request: Request, authorization: Annotated[str | None, Header()] = None
) -> None:
    """Reject the request unless it carries the configured token; no token means open."""
    token: str | None = request.app.state.token
    if token is None:
        return
    scheme, _, supplied = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not secrets.compare_digest(supplied.encode(), token.encode()):
        raise ProblemError(ProblemCode.UNAUTHORIZED, "Missing or invalid bearer token")
