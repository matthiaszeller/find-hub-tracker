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


# (builder, code, push failure reported, session state afterwards)
_ROWS: list[tuple[str, Callable[[], BaseException], ProblemCode, bool, AuthState | None]] = [
    (
        "no_fcm_token",
        _make(_LOC, "LocationRequestNotAcceptedError", stage="no_fcm_token"),
        ProblemCode.PUSH_UNAVAILABLE,
        True,
        None,
    ),
    (
        "fcm_registration_failed",
        _make(_LOC, "LocationRequestNotAcceptedError", stage="fcm_registration_failed"),
        ProblemCode.PUSH_UNAVAILABLE,
        True,
        None,
    ),
    (
        "provider_missing",
        lambda: RuntimeError("FCM receiver provider has not been registered."),
        ProblemCode.PUSH_UNAVAILABLE,
        True,
        None,
    ),
    (
        "provider_none",
        lambda: RuntimeError("FCM receiver provider returned None."),
        ProblemCode.PUSH_UNAVAILABLE,
        True,
        None,
    ),
    (
        "rate_limited",
        _make(_LOC, "LocationRequestNotAcceptedError", stage="rate_limited"),
        ProblemCode.UPSTREAM_ERROR,
        False,
        None,
    ),
    (
        "server_error",
        _make(_LOC, "LocationRequestNotAcceptedError", stage="server_error", status=500),
        ProblemCode.UPSTREAM_ERROR,
        False,
        None,
    ),
    (
        "nova_auth_permanent",
        _make("NovaApi.nova_request", "NovaAuthPermanentError", 401),
        ProblemCode.AUTH_REQUIRED,
        False,
        AuthState.REVOKED,
    ),
    (
        "spot_auth_permanent",
        _make("SpotApi.spot_request", "SpotAuthPermanentError"),
        ProblemCode.AUTH_REQUIRED,
        False,
        AuthState.REVOKED,
    ),
    (
        "invalid_aas",
        _make("Auth.token_retrieval", "InvalidAasTokenError"),
        ProblemCode.AUTH_REQUIRED,
        False,
        AuthState.REVOKED,
    ),
    ("config_entry_auth_failed", _auth_failed, ProblemCode.AUTH_REQUIRED, False, AuthState.REVOKED),
    (
        "shared_key_missing",
        _make(_DECRYPT, "SharedKeyMissingError"),
        ProblemCode.AUTH_REQUIRED,
        False,
        AuthState.INCOMPLETE,
    ),
    ("decryption", _make(_DECRYPT, "DecryptionError"), ProblemCode.DECRYPT_FAILED, False, None),
    (
        "shared_key_mismatch",
        _make(_DECRYPT, "SharedKeyMismatchError"),
        ProblemCode.DECRYPT_FAILED,
        False,
        None,
    ),
    (
        "stale_owner_key",
        _make(_DECRYPT, "StaleOwnerKeyError"),
        ProblemCode.DECRYPT_FAILED,
        False,
        None,
    ),
    (
        "owner_key_invalid",
        _make(_DECRYPT, "OwnerKeyInvalidError"),
        ProblemCode.DECRYPT_FAILED,
        False,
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
        False,
        None,
    ),
    (
        "own_report_identity",
        _make(_DECRYPT, "OwnReportIdentityMismatchError"),
        ProblemCode.DECRYPT_FAILED,
        False,
        None,
    ),
    (
        "owner_key_transient",
        _make(_DECRYPT, "OwnerKeyLookupTransientError"),
        ProblemCode.UPSTREAM_ERROR,
        False,
        None,
    ),
    (
        "nova_error",
        _make("NovaApi.nova_request", "NovaError"),
        ProblemCode.UPSTREAM_ERROR,
        False,
        None,
    ),
    (
        "nova_auth_transient",
        _make("NovaApi.nova_request", "NovaAuthError", 401),
        ProblemCode.UPSTREAM_ERROR,
        False,
        None,
    ),
    (
        "nova_rate_limit",
        _make("NovaApi.nova_request", "NovaRateLimitError"),
        ProblemCode.UPSTREAM_ERROR,
        False,
        None,
    ),
    (
        "spot_error",
        _make("SpotApi.spot_request", "SpotNetworkError"),
        ProblemCode.UPSTREAM_ERROR,
        False,
        None,
    ),
    (
        "spot_empty",
        _make("SpotApi.GetEidInfoForE2eeDevices.get_eid_info_request", "SpotApiEmptyResponseError"),
        ProblemCode.UPSTREAM_ERROR,
        False,
        None,
    ),
    (
        "aiohttp",
        lambda: aiohttp.ClientConnectionError("x"),
        ProblemCode.UPSTREAM_ERROR,
        False,
        None,
    ),
    ("timeout", lambda: TimeoutError(), ProblemCode.UPSTREAM_ERROR, False, None),
    (
        "missing_cache",
        _make("exceptions", "MissingTokenCacheError"),
        ProblemCode.INTERNAL_ERROR,
        False,
        None,
    ),
    (
        "missing_namespace",
        _make("exceptions", "MissingNamespaceError"),
        ProblemCode.INTERNAL_ERROR,
        False,
        None,
    ),
    ("anything_else", lambda: ValueError("boom"), ProblemCode.INTERNAL_ERROR, False, None),
]


@pytest.mark.parametrize(
    ("build", "code", "push_failure", "state"),
    [pytest.param(*row[1:], id=row[0]) for row in _ROWS],
)
def test_error_table(
    tmp_path: Path,
    fork: Any,
    build: Callable[[], BaseException],
    code: ProblemCode,
    push_failure: bool,
    state: AuthState | None,
) -> None:
    failures: list[None] = []
    lost: list[AuthState] = []
    err = map_exception(build(), lost.append, lambda: failures.append(None))
    assert err.code is code
    if code is ProblemCode.AUTH_REQUIRED:
        assert err.detail is not None
        assert err.detail.endswith(AUTH_REQUIRED_DETAIL)
    assert bool(failures) is push_failure
    assert lost == ([state] if state else [])


def test_cancelled_error_is_reraised(tmp_path: Path, fork: Any) -> None:
    with pytest.raises(asyncio.CancelledError):
        map_exception(asyncio.CancelledError(), lambda _: None, lambda: None)


def test_gateway_error_passes_through(tmp_path: Path, fork: Any) -> None:
    original = ProblemError(ProblemCode.DEVICE_NOT_FOUND)
    assert map_exception(original, lambda _: None, lambda: None) is original


async def test_api_flow_revoked_flips_health_and_push_failure_reaches_watchdog(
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
    app = create_app(assemble_services(backend, settings), token=None)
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


def test_create_app_hands_watchdog_failure_hook_to_backend(tmp_path: Path) -> None:
    settings = GatewaySettings(secrets_path=tmp_path / "s.json")
    backend = build_google_backend(settings)
    create_app(assemble_services(backend, settings), token=None)
    assert backend._on_push_failure.__name__ == "report_failure"
