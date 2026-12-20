"""Every row of the P7 error table, built from the real vendored exception classes."""

import asyncio
from collections.abc import Callable
from importlib import import_module
from pathlib import Path
from typing import Any

import aiohttp
import pytest
from findhub_contract import AuthState, ProblemCode
from httpx import ASGITransport, AsyncClient

from findhub_gateway.api.app import create_app
from findhub_gateway.app.settings import GatewaySettings
from findhub_gateway.app.wiring import assemble_services, build_google_backend
from findhub_gateway.errors import AUTH_REQUIRED_DETAIL, ProblemError
from findhub_gateway.google.bootstrap import fork_module
from findhub_gateway.google.error_map import map_exception

_DECRYPT = "NovaApi.ExecuteAction.LocateTracker.decrypt_locations"
_LOC = "NovaApi.ExecuteAction.LocateTracker.location_request"


def _make(module: str, name: str, *args: Any, **kwargs: Any) -> Callable[[], BaseException]:
    def build() -> BaseException:
        return getattr(fork_module(module), name)(*args, **kwargs)  # type: ignore[no-any-return]

    return build


def _auth_failed() -> BaseException:
    return import_module("homeassistant.exceptions").ConfigEntryAuthFailed("x")  # type: ignore[no-any-return]


# (builder, code, credential state it implies)
_ROWS: list[tuple[str, Callable[[], BaseException], ProblemCode, AuthState | None]] = [
    (
        "no_fcm_token",
        _make(_LOC, "LocationRequestNotAcceptedError", stage="no_fcm_token"),
        ProblemCode.PUSH_UNAVAILABLE,
        None,
    ),
    (
        "fcm_registration_failed",
        _make(_LOC, "LocationRequestNotAcceptedError", stage="fcm_registration_failed"),
        ProblemCode.PUSH_UNAVAILABLE,
        None,
    ),
    (
        "provider_missing",
        lambda: RuntimeError("FCM receiver provider has not been registered."),
        ProblemCode.PUSH_UNAVAILABLE,
        None,
    ),
    (
        "provider_none",
        lambda: RuntimeError("FCM receiver provider returned None."),
        ProblemCode.PUSH_UNAVAILABLE,
        None,
    ),
    (
        "rate_limited",
        _make(_LOC, "LocationRequestNotAcceptedError", stage="rate_limited"),
        ProblemCode.UPSTREAM_ERROR,
        None,
    ),
    (
        "server_error",
        _make(_LOC, "LocationRequestNotAcceptedError", stage="server_error", status=500),
        ProblemCode.UPSTREAM_ERROR,
        None,
    ),
    (
        "nova_auth_permanent",
        _make("NovaApi.nova_request", "NovaAuthPermanentError", 401),
        ProblemCode.AUTH_REQUIRED,
        AuthState.REVOKED,
    ),
    (
        "spot_auth_permanent",
        _make("SpotApi.spot_request", "SpotAuthPermanentError"),
        ProblemCode.AUTH_REQUIRED,
        AuthState.REVOKED,
    ),
    (
        "invalid_aas",
        _make("Auth.token_retrieval", "InvalidAasTokenError"),
        ProblemCode.AUTH_REQUIRED,
        AuthState.REVOKED,
    ),
    ("config_entry_auth_failed", _auth_failed, ProblemCode.AUTH_REQUIRED, AuthState.REVOKED),
    (
        "shared_key_missing",
        _make(_DECRYPT, "SharedKeyMissingError"),
        ProblemCode.AUTH_REQUIRED,
        AuthState.INCOMPLETE,
    ),
    ("decryption", _make(_DECRYPT, "DecryptionError"), ProblemCode.DECRYPT_FAILED, None),
    (
        "shared_key_mismatch",
        _make(_DECRYPT, "SharedKeyMismatchError"),
        ProblemCode.DECRYPT_FAILED,
        None,
    ),
    (
        "stale_owner_key",
        _make(_DECRYPT, "StaleOwnerKeyError"),
        ProblemCode.DECRYPT_FAILED,
        None,
    ),
    (
        "owner_key_invalid",
        _make(_DECRYPT, "OwnerKeyInvalidError"),
        ProblemCode.DECRYPT_FAILED,
        None,
    ),
    (
        "owner_key_version",
        _make(
            _DECRYPT,
            "OwnerKeyVersionUnavailableError",
            required_version=2,
            current_version=1,
            bundle_versions=(),
            remedy="login",
        ),
        ProblemCode.DECRYPT_FAILED,
        None,
    ),
    (
        "own_report_identity",
        _make(_DECRYPT, "OwnReportIdentityMismatchError"),
        ProblemCode.DECRYPT_FAILED,
        None,
    ),
    (
        "owner_key_transient",
        _make(_DECRYPT, "OwnerKeyLookupTransientError"),
        ProblemCode.UPSTREAM_ERROR,
        None,
    ),
    (
        "nova_error",
        _make("NovaApi.nova_request", "NovaError"),
        ProblemCode.UPSTREAM_ERROR,
        None,
    ),
    (
        "nova_auth_transient",
        _make("NovaApi.nova_request", "NovaAuthError", 401),
        ProblemCode.UPSTREAM_ERROR,
        None,
    ),
    (
        "nova_rate_limit",
        _make("NovaApi.nova_request", "NovaRateLimitError"),
        ProblemCode.UPSTREAM_ERROR,
        None,
    ),
    (
        "spot_error",
        _make("SpotApi.spot_request", "SpotNetworkError"),
        ProblemCode.UPSTREAM_ERROR,
        None,
    ),
    (
        "spot_empty",
        _make("SpotApi.GetEidInfoForE2eeDevices.get_eid_info_request", "SpotApiEmptyResponseError"),
        ProblemCode.UPSTREAM_ERROR,
        None,
    ),
    (
        "aiohttp",
        lambda: aiohttp.ClientConnectionError("x"),
        ProblemCode.UPSTREAM_ERROR,
        None,
    ),
    ("timeout", lambda: TimeoutError(), ProblemCode.UPSTREAM_ERROR, None),
    (
        "missing_cache",
        _make("exceptions", "MissingTokenCacheError"),
        ProblemCode.INTERNAL_ERROR,
        None,
    ),
    (
        "missing_namespace",
        _make("exceptions", "MissingNamespaceError"),
        ProblemCode.INTERNAL_ERROR,
        None,
    ),
    ("anything_else", lambda: ValueError("boom"), ProblemCode.INTERNAL_ERROR, None),
]


@pytest.mark.parametrize(
    ("build", "code", "state"),
    [pytest.param(*row[1:], id=row[0]) for row in _ROWS],
)
def test_error_table(
    tmp_path: Path,
    fork: Any,
    build: Callable[[], BaseException],
    code: ProblemCode,
    state: AuthState | None,
) -> None:
    err, auth_lost = map_exception(build())
    assert err.code is code
    if code is ProblemCode.AUTH_REQUIRED:
        assert err.detail is not None
        assert err.detail.endswith(AUTH_REQUIRED_DETAIL)
    assert auth_lost is state


def test_cancelled_error_is_reraised(tmp_path: Path, fork: Any) -> None:
    with pytest.raises(asyncio.CancelledError):
        map_exception(asyncio.CancelledError())


def test_gateway_error_passes_through(tmp_path: Path, fork: Any) -> None:
    original = ProblemError(ProblemCode.DEVICE_NOT_FOUND)
    assert map_exception(original).error is original


async def test_api_flow_revoked_flips_health_and_push_failure_wakes_watchdog(
    tmp_path: Path, fork: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    token_cache = fork_module("Auth.token_cache")
    monkeypatch.setattr(token_cache, "_INSTANCES", {}, raising=False)
    monkeypatch.setitem(token_cache._STATE, "default_entry_id", None)
    path = tmp_path / "secrets.json"
    path.write_text('{"aas_token": "a", "shared_key": "k"}')
    settings = GatewaySettings(secrets_path=path)
    no_token = _make(_LOC, "LocationRequestNotAcceptedError", stage="no_fcm_token")
    outcome: list[BaseException] = [no_token()]

    async def locate(device_id: str, name: str, **_: Any) -> list[dict[str, Any]]:
        raise outcome[0]

    async def devices(**_: Any) -> str:
        return GoogleBackendDevices.hex()

    monkeypatch.setattr(fork_module(_LOC), "get_location_data_for_device", locate)
    monkeypatch.setattr(
        fork_module("NovaApi.ListDevices.nbe_list_devices"), "async_request_device_list", devices
    )
    backend = build_google_backend(settings)
    services = assemble_services(backend, settings)
    wakes: list[None] = []
    monkeypatch.setattr(services.watchdog, "report_failure", lambda: wakes.append(None))
    app = create_app(services, token=None)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app), base_url="http://gw") as client,
    ):
        health = (await client.get("/v1/health")).json()
        assert health["auth"]["state"] == "ok"
        listed = await client.get("/v1/devices")
        assert listed.status_code == 200
        response = await client.post("/v1/devices/cid-keys/locate")
        assert response.status_code == 503
        assert response.json()["code"] == "push_unavailable"
        assert wakes == [None]  # LocateService told the watchdog

        outcome[0] = _auth_failed()
        response = await client.post("/v1/devices/cid-keys/locate")
        assert response.status_code == 503
        assert response.json()["code"] == "auth_required"
        health = (await client.get("/v1/health")).json()
        assert health["auth"]["state"] == "revoked"
        assert health["status"] == "down"


class GoogleBackendDevices:
    @staticmethod
    def hex() -> str:
        pb2 = fork_module("ProtoDecoders.DeviceUpdate_pb2")
        device_list = pb2.DevicesList()
        keys = device_list.deviceMetadata.add()
        keys.userDefinedDeviceName = "Keys"
        keys.identifierInformation.canonicIds.canonicId.add(id="cid-keys")
        return device_list.SerializeToString().hex()
