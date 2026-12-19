"""``GoogleBackend``: the ``Backend`` implementation over the vendored Google code."""

import asyncio
import logging
from typing import Any

from findhub_contract import AuthState, Device, LocationReport, ProblemCode

from findhub_gateway.errors import GatewayError
from findhub_gateway.google.bootstrap import fork_module
from findhub_gateway.google.mapping import device_from_row
from findhub_gateway.google.session import GoogleSession, read_auth_state
from findhub_gateway.push import PushChannel
from findhub_gateway.settings import GatewaySettings

_LOGGER = logging.getLogger(__name__)


class GoogleBackend:
    """Real backend. P6 implements start, stop, auth_state and list_devices."""

    def __init__(self, settings: GatewaySettings) -> None:
        self._settings = settings
        self._session = GoogleSession(settings.secrets_path, fork_log_level=settings.fork_log_level)
        self._open = False
        self._skipped_state: AuthState | None = None

    async def start(self) -> None:
        """Open the session if credentials are ``ok``; otherwise stay down (no hot reload)."""
        state = read_auth_state(self._settings.secrets_path)
        if state is not AuthState.OK:
            self._skipped_state = state
            _LOGGER.warning(
                "Google credentials are %s; calls fail with auth_required until the gateway "
                "is restarted after findhub-auth",
                state.value,
            )
            return
        await self._session.open()
        self._open = True

    async def stop(self) -> None:
        """Close the session."""
        if self._open:
            self._open = False
            await self._session.close()

    def auth_state(self) -> AuthState:
        """Current credential state; frozen at the start-time state if start skipped opening."""
        if self._skipped_state is not None:
            return self._skipped_state
        return self._session.auth_state()

    def push_channel(self) -> PushChannel | None:
        raise NotImplementedError("the push channel arrives in P7")

    async def list_devices(self) -> list[Device]:
        """List devices from Google; every failure maps to a ``GatewayError``."""
        if not self._open or self.auth_state() is not AuthState.OK:
            raise GatewayError(ProblemCode.AUTH_REQUIRED)
        try:
            async with asyncio.timeout(self._settings.devices_timeout_s):
                return await self._fetch_devices()
        except GatewayError:
            raise
        except TimeoutError as exc:
            raise GatewayError(ProblemCode.UPSTREAM_ERROR, "device list timed out") from exc
        except Exception as exc:
            _LOGGER.warning("device list failed", exc_info=True)
            raise GatewayError(ProblemCode.UPSTREAM_ERROR, type(exc).__name__) from exc

    async def _fetch_devices(self) -> list[Device]:
        nbe = fork_module("NovaApi.ListDevices.nbe_list_devices")
        decoder = fork_module("ProtoDecoders.decoder")
        pb2 = fork_module("ProtoDecoders.DeviceUpdate_pb2")
        hex_payload = await nbe.async_request_device_list(
            session=self._session.http, cache=self._session.cache, namespace=""
        )
        device_list = decoder.parse_device_list_protobuf(hex_payload)
        rows: list[dict[str, Any]] = decoder.get_devices_with_location(device_list)
        devices: list[Device] = []
        for row in rows:
            device = device_from_row(row, _type_name(pb2, row.get("device_type")))
            if device is not None:
                devices.append(device)
        return devices

    async def locate(self, device_id: str, name: str) -> list[LocationReport]:
        raise NotImplementedError("locate arrives in P7")


def _type_name(pb2: Any, value: object) -> str | None:
    if not isinstance(value, int) or isinstance(value, bool):
        return None
    try:
        return str(pb2.SpotDeviceType.Name(value))
    except ValueError:
        return None
