"""The three routes: parse, call a service, return."""

from typing import Annotated

from fastapi import APIRouter, Body, Depends, Request
from fastapi.responses import JSONResponse, Response
from findhub_contract import DeviceList, Health, HealthStatus, LocateRequest, LocateResult

import findhub_gateway
from findhub_gateway.api.security import require_token
from findhub_gateway.services import GatewayServices, compose_health


def get_services(request: Request) -> GatewayServices:
    """The services ``create_app`` put on the app."""
    services: GatewayServices = request.app.state.services
    return services


type Services = Annotated[GatewayServices, Depends(get_services)]

public = APIRouter(prefix="/v1")
private = APIRouter(prefix="/v1", dependencies=[Depends(require_token)])


@public.get("/health", response_model=Health)
async def health(services: Services) -> Response:
    body = compose_health(
        services.backend.auth_state(), services.watchdog, findhub_gateway.__version__
    )
    return JSONResponse(
        body.model_dump(mode="json"),
        status_code=200 if body.status is HealthStatus.OK else 503,
    )


@private.get("/devices", response_model=DeviceList)
async def devices(services: Services, refresh: bool = False) -> DeviceList:
    return DeviceList(devices=await services.catalog.list(refresh=refresh))


@private.post("/devices/{device_id}/locate", response_model=LocateResult)
async def locate(
    device_id: str, services: Services, body: Annotated[LocateRequest | None, Body()] = None
) -> LocateResult:
    return await services.locator.locate(device_id, (body or LocateRequest()).timeout_s)
