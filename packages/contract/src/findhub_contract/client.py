"""Async HTTP client for the gateway."""

from typing import Self
from urllib.parse import quote

import httpx
from pydantic import BaseModel, ValidationError

from findhub_contract.errors import GatewayError, GatewayUnreachable, error_from_problem
from findhub_contract.models import (
    Device,
    DeviceList,
    Health,
    LocateRequest,
    LocateResult,
    Problem,
)

_DEFAULT_LOCATE_TIMEOUT_S = 65
_LOCATE_HTTP_MARGIN_S = 10


class GatewayClient:
    """Thin client; no retries, no caching. ``base_url`` includes ``/v1``."""

    def __init__(
        self,
        base_url: str,
        *,
        token: str | None = None,
        request_timeout_s: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        self._timeout_s = request_timeout_s
        self._http = httpx.AsyncClient(
            base_url=base_url.rstrip("/") + "/",
            headers=headers,
            timeout=request_timeout_s,
            transport=transport,
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    async def health(self) -> Health:
        response = await self._send("GET", "health")
        if response.status_code in (200, 503):
            try:
                return Health.model_validate_json(response.content)
            except ValidationError:
                if response.status_code == 200:
                    raise GatewayUnreachable(
                        "unexpected response body", detail=_snippet(response)
                    ) from None
        raise _error_for(response)

    async def devices(self, *, refresh: bool = False) -> list[Device]:
        params = {"refresh": "true"} if refresh else None
        response = await self._send("GET", "devices", params=params)
        return _parse(response, DeviceList).devices

    async def locate(self, device_id: str, *, timeout_s: int | None = None) -> LocateResult:
        effective = timeout_s or _DEFAULT_LOCATE_TIMEOUT_S
        body = LocateRequest(timeout_s=effective).model_dump(mode="json")
        read_s = effective + _LOCATE_HTTP_MARGIN_S
        timeout = httpx.Timeout(self._timeout_s, read=max(read_s, self._timeout_s))
        response = await self._send(
            "POST", f"devices/{quote(device_id, safe='')}/locate", json=body, http_timeout=timeout
        )
        return _parse(response, LocateResult)

    async def _send(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        json: object = None,
        http_timeout: httpx.Timeout | None = None,
    ) -> httpx.Response:
        try:
            if http_timeout is None:
                return await self._http.request(method, path, params=params, json=json)
            return await self._http.request(
                method, path, params=params, json=json, timeout=http_timeout
            )
        except httpx.TimeoutException as exc:
            raise GatewayUnreachable("gateway request timed out", detail=str(exc)) from exc
        except httpx.HTTPError as exc:
            raise GatewayUnreachable(detail=f"{type(exc).__name__}: {exc}") from exc


def _snippet(response: httpx.Response) -> str:
    return f"HTTP {response.status_code}: {response.text[:200]}"


def _error_for(response: httpx.Response) -> GatewayError:
    try:
        return error_from_problem(Problem.model_validate_json(response.content))
    except ValidationError:
        return GatewayUnreachable("response is not a problem body", detail=_snippet(response))


def _parse[M: BaseModel](response: httpx.Response, model: type[M]) -> M:
    if response.status_code != 200:
        raise _error_for(response)
    try:
        return model.model_validate_json(response.content)
    except ValidationError as exc:
        raise GatewayUnreachable("unexpected response body", detail=str(exc)) from exc
