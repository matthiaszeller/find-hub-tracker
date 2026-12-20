"""``GoogleBackend``: the ``Backend`` implementation over the vendored Google code."""

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from findhub_contract import AuthState, Device, LocationReport, ProblemCode

from findhub_gateway.app.settings import GatewaySettings
from findhub_gateway.errors import AUTH_REQUIRED_DETAIL, ProblemError
from findhub_gateway.google.bootstrap import fork_module
from findhub_gateway.google.error_map import map_exception
from findhub_gateway.google.fcm import FcmPushChannel, PushNotStartedError
from findhub_gateway.google.mapping import device_from_row, report_from_row, type_name
from findhub_gateway.google.session import GoogleSession, read_auth_state
from findhub_gateway.services import PushChannel

_LOGGER = logging.getLogger(__name__)


class GoogleBackend:
    """Real backend over the vendored Google code."""

    def __init__(self, settings: GatewaySettings) -> None:
        self._settings = settings
        self._session = GoogleSession(settings.secrets_path, fork_log_level=settings.fork_log_level)
        self._auth = AuthState.MISSING
        self._channel: FcmPushChannel | None = None
        self._on_push_failure: Callable[[], None] = _no_hook

    async def start(self) -> None:
        """Read the credential state once, then bring up session and push channel if it is ``ok``.

        The state is held here until restart (no hot reload); a revoked or incomplete login
        seen later replaces it.

        A failure is logged and leaves the channel unstarted: it reports unhealthy and the
        push watchdog's restart retries, ending in its give-up path. It never propagates.
        """
        state = read_auth_state(self._settings.secrets_path)
        self._auth = state
        if state is not AuthState.OK:
            _LOGGER.warning(
                "Google credentials are %s; calls fail with auth_required until the gateway "
                "is restarted after findhub-auth",
                state.value,
            )
            return
        # Kept even if its start fails, so the watchdog can restart it; its start opens the session.
        self._channel = FcmPushChannel(self._session)
        try:
            await self._channel.start()
        except Exception:
            _LOGGER.exception("starting the Google backend failed; the watchdog will retry")

    async def stop(self) -> None:
        """Stop the push channel, then close the session."""
        channel, self._channel = self._channel, None
        if channel is not None:
            await channel.stop()
        await self._session.close()

    def set_push_failure_hook(self, hook: Callable[[], None]) -> None:
        """Set the callback run when a locate sees a push problem (``create_app`` sets it)."""
        self._on_push_failure = hook

    def auth_state(self) -> AuthState:
        """Credential state: read at ``start``, lowered when Google rejects the login."""
        return self._auth

    def _mark_auth(self, state: AuthState) -> None:
        self._auth = state

    def push_channel(self) -> PushChannel | None:
        """The FCM channel while started and auth is ok, else ``None``."""
        return self._channel if self.auth_state() is AuthState.OK else None

    async def list_devices(self) -> list[Device]:
        """List devices from Google; every failure maps to a ``ProblemError``."""
        if self.auth_state() is not AuthState.OK:
            raise ProblemError(ProblemCode.AUTH_REQUIRED, AUTH_REQUIRED_DETAIL)
        if not self._session.is_open:
            raise ProblemError(ProblemCode.INTERNAL_ERROR, "the Google session is not open")
        try:
            async with asyncio.timeout(self._settings.devices_timeout_s):
                return await fetch_devices(self._session.http, self._session.cache)
        except Exception as exc:
            raise map_exception(exc, self._mark_auth, self._on_push_failure) from exc

    async def locate(self, device_id: str, name: str) -> list[LocationReport]:
        """Call the fork once and map the result; the caller applies the deadline.

        An empty fork result means the request was accepted: with no push seen it is
        ``locate_timeout``; with a push seen the device answered and nothing is known.
        """
        channel = self._channel
        if channel is None or self.auth_state() is not AuthState.OK:
            raise ProblemError(ProblemCode.AUTH_REQUIRED, AUTH_REQUIRED_DETAIL)
        try:
            proxy = channel.proxy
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
            self._on_push_failure()
            raise ProblemError(ProblemCode.PUSH_UNAVAILABLE, "push listener not started") from exc
        except Exception as exc:
            raise map_exception(exc, self._mark_auth, self._on_push_failure) from exc
        if not rows:
            if proxy.push_seen(device_id):
                return []
            raise ProblemError(ProblemCode.LOCATE_TIMEOUT, "accepted, no push within 30 s")
        reports = (report_from_row(row) for row in rows)
        return [report for report in reports if report is not None]


async def fetch_devices(http: Any, cache: Any) -> list[Device]:
    """List the account's devices: request, decode, map. Raises the fork's exceptions."""
    nbe = fork_module("NovaApi.ListDevices.nbe_list_devices")
    decoder = fork_module("ProtoDecoders.decoder")
    pb2 = fork_module("ProtoDecoders.DeviceUpdate_pb2")
    hex_payload = await nbe.async_request_device_list(session=http, cache=cache, namespace="")
    device_list = decoder.parse_device_list_protobuf(hex_payload)
    rows: list[dict[str, Any]] = decoder.get_devices_with_location(device_list)
    devices: list[Device] = []
    for row in rows:
        device = device_from_row(row, type_name(pb2, row.get("device_type")))
        if device is not None:
            devices.append(device)
    return devices


def _no_hook() -> None:
    """Default push-failure hook."""
