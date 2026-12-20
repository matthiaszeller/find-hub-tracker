"""``GoogleBackend``: the ``Backend`` implementation over the vendored Google code."""

import logging
from typing import Any

from findhub_contract import AuthState, Device, LocationReport, ProblemCode

from findhub_gateway.errors import ProblemError, locate_timeout
from findhub_gateway.google.bootstrap import fork_module
from findhub_gateway.google.error_map import map_exception
from findhub_gateway.google.fcm import FcmPushChannel, PushNotStartedError
from findhub_gateway.google.mapping import device_from_row, report_from_row, type_name
from findhub_gateway.google.session import GoogleSession
from findhub_gateway.services import PushChannel

_LOGGER = logging.getLogger(__name__)


class GoogleBackend:
    """Real backend over the vendored Google code."""

    def __init__(self, session: GoogleSession, channel: FcmPushChannel):
        self._session = session
        self._channel = channel
        self._auth = AuthState.MISSING
        self._push_started = False

    async def start(self) -> None:
        """Read the credential state once, then bring up session and push channel if it is ``ok``.

        The state is held here until restart (no hot reload); a revoked or incomplete login
        seen later replaces it.

        A failure is logged and leaves the channel unstarted: it reports unhealthy and the
        push watchdog's restart retries, ending in its give-up path. It never propagates.
        """
        state = self._session.read_auth_state()
        self._auth = state
        if state is not AuthState.OK:
            _LOGGER.warning(
                "Google credentials are %s; calls fail with auth_required until the gateway "
                "is restarted after findhub-auth",
                state.value,
            )
            return
        # Offered to the watchdog even if its start fails, so it can restart it; the channel's
        # start opens the session.
        self._push_started = True
        try:
            await self._channel.start()
        except Exception:
            _LOGGER.exception("starting the Google backend failed; the watchdog will retry")

    async def stop(self) -> None:
        """Stop the push channel, then close the session."""
        if self._push_started:
            self._push_started = False
            await self._channel.stop()
        await self._session.close()

    def auth_state(self) -> AuthState:
        """Credential state: read at ``start``, lowered when Google rejects the login."""
        return self._auth

    def _map(self, exc: BaseException) -> ProblemError:
        """Map ``exc`` and lower the credential state if the mapping says Google rejected it."""
        mapped = map_exception(exc)
        if mapped.auth_lost is not None:
            self._auth = mapped.auth_lost
        return mapped.error

    def push_channel(self) -> PushChannel | None:
        """The FCM channel once ``start`` has begun, while auth is ok; else ``None``."""
        return self._channel if self._push_started and self._auth is AuthState.OK else None

    async def list_devices(self) -> list[Device]:
        """List devices from Google; every failure maps to a ``ProblemError``."""
        if not self._session.is_open:
            raise ProblemError(ProblemCode.INTERNAL_ERROR, "the Google session is not open")
        try:
            return await fetch_devices(self._session.http, self._session.cache)
        except Exception as exc:
            raise self._map(exc) from exc

    async def locate(self, device_id: str, name: str) -> list[LocationReport]:
        """Call the fork once and map the result; the caller applies the deadline.

        The fork's own wait for a push ends after its ``LOCATION_REQUEST_TIMEOUT_S``.

        An empty fork result means the request was accepted: with no push seen it is
        ``locate_timeout``; with a push seen the device answered and nothing is known.
        """
        if not self._push_started:
            raise ProblemError(ProblemCode.PUSH_UNAVAILABLE, "push listener not started")
        try:
            proxy = self._channel.proxy
            proxy.begin(device_id)
            request = fork_module("NovaApi.ExecuteAction.LocateTracker.location_request")
            rows: list[dict[str, Any]] = await request.get_location_data_for_device(
                device_id,
                name,
                session=self._session.http,
                cache=self._session.cache,
                namespace="",
            )
        except PushNotStartedError as exc:
            raise ProblemError(ProblemCode.PUSH_UNAVAILABLE, "push listener not started") from exc
        except Exception as exc:
            raise self._map(exc) from exc
        if not rows:
            if proxy.push_seen(device_id):
                return []
            limit_s = fork_module("const").LOCATION_REQUEST_TIMEOUT_S
            raise locate_timeout(limit_s, f"accepted, no push within {limit_s} s")
        reports = (report_from_row(row) for row in rows)
        return [report for report in reports if report is not None]


async def fetch_device_rows(http: Any, cache: Any) -> list[dict[str, Any]]:
    """The account's raw device rows: request and decode. Raises the fork's exceptions."""
    nbe = fork_module("NovaApi.ListDevices.nbe_list_devices")
    decoder = fork_module("ProtoDecoders.decoder")
    hex_payload = await nbe.async_request_device_list(session=http, cache=cache, namespace="")
    device_list = decoder.parse_device_list_protobuf(hex_payload)
    rows: list[dict[str, Any]] = decoder.get_devices_with_location(device_list)
    return rows


async def fetch_devices(http: Any, cache: Any) -> list[Device]:
    """List the account's devices: request, decode, map. Raises the fork's exceptions."""
    pb2 = fork_module("ProtoDecoders.DeviceUpdate_pb2")
    devices: list[Device] = []
    for row in await fetch_device_rows(http, cache):
        device = device_from_row(row, type_name(pb2, row.get("device_type")))
        if device is not None:
            devices.append(device)
    return devices
