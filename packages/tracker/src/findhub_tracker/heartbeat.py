"""Healthchecks-style heartbeat pings."""

import logging

import httpx

_log = logging.getLogger("findhub_tracker.heartbeat")


class Heartbeat:
    """Pings a monitoring URL after each cycle."""

    def __init__(self, url: str, client: httpx.AsyncClient, *, timeout_s: float = 10) -> None:
        self._url = url.rstrip("/")
        self._client = client
        self._timeout_s = timeout_s

    async def ping(self, *, ok: bool) -> None:
        """GET the URL (or URL + ``/fail``). Errors are logged, never raised."""
        target = self._url if ok else self._url + "/fail"
        try:
            response = await self._client.get(target, timeout=self._timeout_s)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            # The URL is a secret: log only the exception type.
            _log.warning("heartbeat ping failed: %s", type(exc).__name__)
