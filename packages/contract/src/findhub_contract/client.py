"""Async HTTP client for the gateway.

The tracker uses ``GatewayClient`` to reach the gateway over HTTP. It is a thin
wrapper around an injected ``httpx.AsyncClient`` with no retries and no caching. Every
failure is raised as a ``GatewayError``; callers switch on its ``code``.
"""

from typing import Final, Self
from urllib.parse import quote

import httpx
from pydantic import BaseModel, ValidationError

from findhub_contract.errors import BAD_RESPONSE_CODE, GatewayError, GatewayUnreachable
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

    Use it as an async context manager, or call ``aclose`` when done; either closes the
    ``httpx.AsyncClient`` it was given.
    """

    def __init__(
        self, http: httpx.AsyncClient, *, locate_timeout_s: int = DEFAULT_LOCATE_TIMEOUT_S
    ) -> None:
        """Create a client on a configured httpx client.

        Args:
            http: Client with the gateway base URL (including the ``/v1`` prefix), the
                bearer header and the transport timeouts already set.
            locate_timeout_s: Seconds the gateway waits for a fix in ``locate``.

        Raises:
            ValueError: If ``locate_timeout_s`` is outside the contract's range; a wiring
                mistake, so it fails at construction, not on every cycle.
        """
        try:
            self._locate_body = LocateRequest(timeout_s=locate_timeout_s).model_dump(mode="json")
        except ValidationError as exc:
            raise ValueError(f"locate_timeout_s={locate_timeout_s} is out of range") from exc
        self._http = http
        self._locate_timeout_s = locate_timeout_s

    @classmethod
    def from_url(
        cls,
        base_url: str,
        *,
        token: str | None = None,
        request_timeout_s: float = DEFAULT_REQUEST_TIMEOUT_S,
        locate_timeout_s: int = DEFAULT_LOCATE_TIMEOUT_S,
    ) -> Self:
        """Build the usual httpx client for a gateway URL and wrap it.

        Args:
            base_url: Gateway base URL, including the ``/v1`` path prefix.
            token: Bearer token. When set, it is sent as ``Authorization: Bearer <token>``.
            request_timeout_s: Default timeout in seconds for each HTTP request.
            locate_timeout_s: Gateway-side wait for ``locate``.

        Raises:
            ValueError: If ``locate_timeout_s`` is outside the contract's range.
        """
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        http = httpx.AsyncClient(base_url=base_url, headers=headers, timeout=request_timeout_s)
        return cls(http, locate_timeout_s=locate_timeout_s)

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
            GatewayUnreachable: On transport errors and timeouts.
            GatewayError: With the problem's code for an error response, or ``bad_response``
                if the body does not parse.
        """
        response = await self._send("GET", "health")
        if response.status_code in (200, 503):
            try:
                return Health.model_validate_json(response.content)
            except ValidationError:
                if response.status_code == 200:
                    raise _bad_response(response) from None
        raise _error_for(response)

    async def devices(self, *, refresh: bool = False) -> list[Device]:
        """List the devices known to the gateway.

        Args:
            refresh: If true, ask the gateway to refresh its device list first
                (``GET /devices?refresh=true``).

        Returns:
            The devices in the order the gateway returns them.

        Raises:
            GatewayUnreachable: On transport errors and timeouts.
            GatewayError: With the problem's code for an error response, or ``bad_response``
                if the body does not parse.
        """
        params = {"refresh": "true"} if refresh else None
        response = await self._send("GET", "devices", params=params)
        return _parse(response, DeviceList).devices

    async def locate(self, device_id: str) -> LocateResult:
        """Ask the gateway to locate a device.

        The device id is URL-quoted. The HTTP read timeout is the client's
        ``locate_timeout_s`` plus 10 seconds, so the gateway's own locate timeout (a
        ``locate_timeout`` problem) arrives before the client gives up.

        Args:
            device_id: Gateway-side id of the device.

        Returns:
            The locate result, with reports newest first.

        Raises:
            GatewayUnreachable: On transport errors and timeouts.
            GatewayError: With the problem's code for an error response (for example
                ``device_not_found`` or ``locate_timeout``), or ``bad_response`` if the body
                does not parse.
        """
        base = self._http.timeout
        read = (
            None
            if base.read is None
            else max(self._locate_timeout_s + _LOCATE_HTTP_MARGIN_S, base.read)
        )
        timeout = httpx.Timeout(connect=base.connect, read=read, write=base.write, pool=base.pool)
        response = await self._send(
            "POST",
            f"devices/{quote(device_id, safe='')}/locate",
            json=self._locate_body,
            http_timeout=timeout,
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
            http_timeout: Optional per-request timeout that overrides the httpx client's own.

        Returns:
            The raw response, whatever its status code.

        Raises:
            GatewayUnreachable: On timeouts and other httpx errors.
        """
        try:
            return await self._http.request(
                method, path, params=params, json=json, timeout=http_timeout or self._http.timeout
            )
        except httpx.TimeoutException as exc:
            raise GatewayUnreachable("gateway request timed out", detail=str(exc)) from exc
        except httpx.HTTPError as exc:
            raise GatewayUnreachable(detail=f"{type(exc).__name__}: {exc}") from exc


def _snippet(response: httpx.Response) -> str:
    """Return the status and the first 200 characters of a response body, for error details."""
    return f"HTTP {response.status_code}: {response.text[:200]}"


def _bad_response(response: httpx.Response) -> GatewayError:
    """The error for a response that arrived but whose body is not what the API promises."""
    return GatewayError(
        BAD_RESPONSE_CODE,
        status=response.status_code,
        title="unexpected response body",
        detail=_snippet(response),
    )


def _error_for(response: httpx.Response) -> GatewayError:
    """Build the error for a non-success response from its problem body.

    Falls back to ``bad_response`` when the body is not a problem document.
    """
    try:
        problem = Problem.model_validate_json(response.content)
    except ValidationError:
        return _bad_response(response)
    return GatewayError(
        problem.code, status=response.status_code, title=problem.title, detail=problem.detail
    )


def _parse[M: BaseModel](response: httpx.Response, model: type[M]) -> M:
    """Parse a 200 response body into ``model``.

    Args:
        response: The HTTP response.
        model: The pydantic model to validate the body against.

    Returns:
        The validated model instance.

    Raises:
        GatewayError: With the problem's code if the status is not 200, or ``bad_response``
            if the body does not validate as ``model``.
    """
    if response.status_code != 200:
        raise _error_for(response)
    try:
        return model.model_validate_json(response.content)
    except ValidationError:
        raise _bad_response(response) from None
