"""FastAPI app: routes, auth, problem handlers."""

import asyncio
import logging
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from findhub_contract import (
    AuthHealth,
    AuthState,
    DeviceList,
    Health,
    HealthStatus,
    ProblemCode,
    PushHealth,
)

import findhub_gateway
from findhub_gateway.backend import Backend
from findhub_gateway.devices import DeviceCatalog
from findhub_gateway.errors import GatewayError, problem_response
from findhub_gateway.settings import GatewaySettings

log = logging.getLogger(__name__)

STOP_TIMEOUT_S = 10


def _compose_health(backend: Backend) -> Health:
    auth = backend.auth_state()
    channel = backend.push_channel()
    push = PushHealth(connected=False)
    if channel is not None:
        snap = channel.snapshot()
        last = (
            datetime.now(UTC) - timedelta(seconds=snap.seconds_since_activity)
            if snap.seconds_since_activity is not None
            else None
        )
        push = PushHealth(connected=snap.healthy, last_message_at=last)
    status = HealthStatus.OK if auth is AuthState.OK else HealthStatus.DOWN
    return Health(
        status=status,
        version=findhub_gateway.__version__,
        auth=AuthHealth(state=auth),
        push=push,
    )


def create_app(settings: GatewaySettings, backend: Backend) -> FastAPI:
    """Build the gateway app around ``backend``."""
    catalog = DeviceCatalog(
        backend, ttl_s=settings.device_cache_ttl_s, timeout_s=settings.devices_timeout_s
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await backend.start()
        try:
            yield
        finally:
            try:
                async with asyncio.timeout(STOP_TIMEOUT_S):
                    await backend.stop()
            except Exception:
                log.exception("backend stop failed")

    app = FastAPI(title="Find Hub gateway", version=findhub_gateway.__version__, lifespan=lifespan)

    token = settings.gateway_token.get_secret_value() if settings.gateway_token else None

    async def require_token(authorization: Annotated[str | None, Header()] = None) -> None:
        if token is None:
            return
        scheme, _, supplied = (authorization or "").partition(" ")
        if scheme.lower() != "bearer" or not secrets.compare_digest(
            supplied.encode(), token.encode()
        ):
            raise GatewayError(ProblemCode.UNAUTHORIZED, "Missing or invalid bearer token")

    @app.exception_handler(GatewayError)
    async def _gateway_error(_: Request, exc: GatewayError) -> JSONResponse:
        return problem_response(exc)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        detail = "; ".join(
            f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()
        )
        return problem_response(GatewayError(ProblemCode.INVALID_REQUEST, detail))

    @app.exception_handler(Exception)
    async def _unexpected(_: Request, exc: Exception) -> JSONResponse:
        log.error("unhandled error", exc_info=exc)
        return problem_response(GatewayError(ProblemCode.INTERNAL_ERROR))

    public = APIRouter(prefix="/v1")
    private = APIRouter(prefix="/v1", dependencies=[Depends(require_token)])

    @public.get("/health", response_model=Health)
    async def health() -> Response:
        body = _compose_health(backend)
        return JSONResponse(
            body.model_dump(mode="json"),
            status_code=200 if body.status is HealthStatus.OK else 503,
        )

    @private.get("/devices", response_model=DeviceList)
    async def devices(refresh: bool = False) -> DeviceList:
        if backend.auth_state() is not AuthState.OK:
            raise GatewayError(ProblemCode.AUTH_REQUIRED, "Run findhub-auth on the host")
        return DeviceList(devices=await catalog.list(refresh=refresh))

    @private.post("/devices/{device_id}/locate")
    async def locate(device_id: str) -> Response:
        raise GatewayError(ProblemCode.INTERNAL_ERROR, "not implemented")

    app.include_router(public)
    app.include_router(private)
    return app
