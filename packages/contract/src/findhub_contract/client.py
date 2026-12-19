"""Async HTTP client for the gateway.

The tracker uses ``GatewayClient`` to reach the gateway over HTTP. It is a thin
wrapper around httpx with no retries and no caching. Every failure is raised as a
``GatewayError`` subclass from ``findhub_contract.errors``.
"""

from typing import Final, Self
from urllib.parse import quote

import httpx
from pydantic import BaseModel, ValidationError

from findhub_contract.errors import GatewayError, GatewayUnreachable, error_from_problem
from findhub_contract.models import (
    DEFAULT_LOCATE_TIMEOUT_S,
    Device,
    DeviceList,
    Health,
    LocateRequest,
    LocateResult,
    Problem,
)

DEFAULT_REQUEST_TIMEOUT_S: Final = 10.0
_LOCATE_HTTP_MARGIN_S: Final = 10


class GatewayClient:
    """Thin async client for the gateway API; no retries, no caching.

    Use it as an async context manager, or call ``aclose`` when done.
    """

    def __init__(
        self,
        base_url: str,
        *,
        token: str | None = None,
        request_timeout_s: float = DEFAULT_REQUEST_TIMEOUT_S,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Create a client bound to one gateway.

        Args:
            base_url: Gateway base URL, including the ``/v1`` path prefix.
            token: Bearer token. When set, it is sent as ``Authorization: Bearer <token>``.
            request_timeout_s: Default timeout in seconds for each HTTP request.
            transport: Optional httpx transport, used by tests to avoid the network.
        """
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        self._timeout_s = request_timeout_s
        self._http = httpx.AsyncClient(
            base_url=base_url.rstrip("/") + "/",
            headers=headers,
            timeout=request_timeout_s,
            transport=transport,
        )

    async def __aenter__(self) -> Self:
        """Return the client for use in an ``async with`` block."""
        return self

    async def __aexit__(self, *exc: object) -> None:
        """Close the client when leaving an ``async with`` block."""
        await self.aclose()

    async def aclose(self) -> None:
        """Close the underlying HTTP connection pool."""
        await self._http.aclose()

    async def health(self) -> Health:
        """Fetch the gateway health status from ``GET /health``.

        The endpoint needs no token. A 200 or 503 response with a valid ``Health``
        body is returned as ``Health``, so callers can read the status from it.

        Returns:
            The parsed health body.

        Raises:
            GatewayUnreachable: On transport errors, timeouts, or an unparseable 200 body.
            GatewayError: For any other error status, mapped from the problem body.
        """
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
        """List the devices known to the gateway.

        Args:
            refresh: If true, ask the gateway to refresh its device list first
                (``GET /devices?refresh=true``).

        Returns:
            The devices in the order the gateway returns them.

        Raises:
            GatewayUnreachable: On transport errors, timeouts, or an unparseable body.
            GatewayError: For any error status, mapped from the problem body.
        """
        params = {"refresh": "true"} if refresh else None
        response = await self._send("GET", "devices", params=params)
        return _parse(response, DeviceList).devices

    async def locate(self, device_id: str, *, timeout_s: int | None = None) -> LocateResult:
        """Ask the gateway to locate a device.

        The device id is URL-quoted. The HTTP read timeout is ``timeout_s`` plus 10
        seconds, so the gateway's own locate timeout (a ``locate_timeout`` problem)
        arrives before the client gives up.

        Args:
            device_id: Gateway-side id of the device.
            timeout_s: Seconds the gateway waits for a fix. ``None`` means the default (65).

        Returns:
            The locate result, with reports newest first.

        Raises:
            ValueError: If ``timeout_s`` is outside the contract's range (checked before
                sending); a wiring mistake, not a gateway failure.
            DeviceNotFound: If the device is unknown to the gateway.
            LocateTimeout: If the gateway's locate wait expired.
            GatewayUnreachable: On transport errors, timeouts, or an unparseable body.
            GatewayError: For any other error status, mapped from the problem body.
        """
        effective = DEFAULT_LOCATE_TIMEOUT_S if timeout_s is None else timeout_s
        try:
            body = LocateRequest(timeout_s=effective).model_dump(mode="json")
        except ValidationError as exc:
            raise ValueError(f"locate timeout_s={effective} is out of range") from exc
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
        """Send one request and map transport failures to ``GatewayUnreachable``.

        Args:
            method: HTTP method.
            path: Path relative to the base URL.
            params: Optional query parameters.
            json: Optional JSON body.
            http_timeout: Optional per-request timeout that overrides the client default.

        Returns:
            The raw response, whatever its status code.

        Raises:
            GatewayUnreachable: On timeouts and other httpx errors.
        """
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
    """Return the status and the first 200 characters of a response body, for error details."""
    return f"HTTP {response.status_code}: {response.text[:200]}"


def _error_for(response: httpx.Response) -> GatewayError:
    """Build the client exception for an error response.

    Returns the mapped ``GatewayError`` when the body is a problem document, and
    ``GatewayUnreachable`` when it is not.
    """
    try:
        return error_from_problem(Problem.model_validate_json(response.content))
    except ValidationError:
        return GatewayUnreachable("response is not a problem body", detail=_snippet(response))


def _parse[M: BaseModel](response: httpx.Response, model: type[M]) -> M:
    """Parse a 200 response body into ``model``.

    Args:
        response: The HTTP response.
        model: The pydantic model to validate the body against.

    Returns:
        The validated model instance.

    Raises:
        GatewayError: If the status is not 200, mapped from the problem body.
        GatewayUnreachable: If a 200 body does not validate as ``model``.
    """
    if response.status_code != 200:
        raise _error_for(response)
    try:
        return model.model_validate_json(response.content)
    except ValidationError as exc:
        raise GatewayUnreachable("unexpected response body", detail=str(exc)) from exc
