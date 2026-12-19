"""FastAPI app: routes, auth, problem handlers."""

import asyncio
import logging
import secrets
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import APIRouter, Body, Depends, FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from findhub_contract import (
    AuthState,
    DeviceList,
    Health,
    HealthStatus,
    LocateRequest,
    LocateResult,
    ProblemCode,
)

import findhub_gateway
from findhub_gateway.backend import Backend
from findhub_gateway.devices import DeviceCatalog
from findhub_gateway.errors import AUTH_REQUIRED_DETAIL, GatewayError, problem_response
from findhub_gateway.health import compose_health
from findhub_gateway.locate import LocateService
from findhub_gateway.push import PushWatchdog
from findhub_gateway.settings import GatewaySettings

log = logging.getLogger(__name__)

STOP_TIMEOUT_S = 10


def create_app(
    settings: GatewaySettings,
    backend: Backend,
    *,
    on_give_up: Callable[[], None] = lambda: None,
) -> FastAPI:
    """Build the gateway app around ``backend``; ``on_give_up`` fires if push never recovers."""
    watchdog = PushWatchdog(backend.push_channel, settings, on_give_up=on_give_up)
    if (set_hook := getattr(backend, "set_push_failure_hook", None)) is not None:
        set_hook(watchdog.report_failure)  # optional: only the Google backend reports push errors
    catalog = DeviceCatalog(
        backend, ttl_s=settings.device_cache_ttl_s, timeout_s=settings.devices_timeout_s
    )
    locator = LocateService(
        backend,
        catalog,
        max_concurrent=settings.max_concurrent_locates,
        push_ready=watchdog.is_ready,
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            async with asyncio.timeout(settings.push_restart_timeout_s):
                await backend.start()
        except Exception:  # includes the timeout; the watchdog takes over from here
            log.exception("backend start failed; the push watchdog will retry")
        await watchdog.check_once()
        watchdog_task = asyncio.create_task(watchdog.run(), name="push-watchdog")
        try:
            yield
        finally:
            watchdog_task.cancel()
            await asyncio.gather(watchdog_task, return_exceptions=True)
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
        body = compose_health(backend.auth_state(), watchdog, findhub_gateway.__version__)
        return JSONResponse(
            body.model_dump(mode="json"),
            status_code=200 if body.status is HealthStatus.OK else 503,
        )

    @private.get("/devices", response_model=DeviceList)
    async def devices(refresh: bool = False) -> DeviceList:
        if backend.auth_state() is not AuthState.OK:
            raise GatewayError(ProblemCode.AUTH_REQUIRED, AUTH_REQUIRED_DETAIL)
        return DeviceList(devices=await catalog.list(refresh=refresh))

    @private.post("/devices/{device_id}/locate", response_model=LocateResult)
    async def locate(
        device_id: str, body: Annotated[LocateRequest | None, Body()] = None
    ) -> LocateResult:
        return await locator.locate(device_id, (body or LocateRequest()).timeout_s)

    app.include_router(public)
    app.include_router(private)
    return app
