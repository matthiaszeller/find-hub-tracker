"""Device mapping and ``GoogleBackend.list_devices`` over a built protobuf."""

import asyncio
from datetime import UTC, datetime
from importlib import import_module
from pathlib import Path
from typing import Any

import pytest
from findhub_contract import AuthState, ProblemCode

from findhub_gateway.app.settings import GatewaySettings
from findhub_gateway.errors import ProblemError
from findhub_gateway.google.backend import GoogleBackend
from findhub_gateway.google.bootstrap import fork_module
from findhub_gateway.google.mapping import device_from_row, type_name


def test_device_from_row_full() -> None:
    device = device_from_row(
        {
            "id": "c1",
            "name": "Keys",
            "manufacturer": "Chipolo",
            "model": "One",
            "image_url": "https://x/y.png",
            "pair_date": 1_700_000_000,
        },
        "DEVICE_TYPE_KEYS",
    )
    assert device is not None
    assert (device.id, device.name, device.type) == ("c1", "Keys", "keys")
    assert device.manufacturer == "Chipolo"
    assert device.paired_at == datetime(2023, 11, 14, 22, 13, 20, tzinfo=UTC)


def test_device_from_row_fallbacks() -> None:
    row = {"id": "c1", "name": "", "name_from_model": "Pixel", "manufacturer": " "}
    device = device_from_row(row, None)
    assert device is not None
    assert (device.name, device.type, device.manufacturer, device.paired_at) == (
        "Pixel",
        "unknown",
        None,
        None,
    )
    named_by_id = device_from_row({"id": "c2", "name": None}, "DEVICE_TYPE_UNKNOWN")
    assert named_by_id is not None
    assert (named_by_id.name, named_by_id.type) == ("c2", "unknown")


def test_device_from_row_drops_rows_without_id() -> None:
    assert device_from_row({"id": "", "name": "x"}, None) is None
    assert device_from_row({"name": "x"}, None) is None


@pytest.fixture
def secrets(tmp_path: Path, fork: Any, monkeypatch: pytest.MonkeyPatch) -> Path:
    token_cache = fork_module("Auth.token_cache")
    monkeypatch.setattr(token_cache, "_INSTANCES", {}, raising=False)
    monkeypatch.setitem(token_cache._STATE, "default_entry_id", None)
    path = tmp_path / "secrets.json"
    path.write_text('{"aas_token": "a", "shared_key": "k"}')
    return path


def _device_list_hex() -> str:
    pb2 = fork_module("ProtoDecoders.DeviceUpdate_pb2")
    device_list = pb2.DevicesList()
    keys = device_list.deviceMetadata.add()
    keys.userDefinedDeviceName = "House keys"
    keys.identifierInformation.canonicIds.canonicId.add(id="cid-keys")
    registration = keys.information.deviceRegistration
    registration.deviceTypeInformation.deviceType = pb2.SpotDeviceType.Value("DEVICE_TYPE_KEYS")
    registration.pairDate = 1_700_000_000
    registration.manufacturer = "Chipolo"
    registration.model = "One"
    other = device_list.deviceMetadata.add()
    other.userDefinedDeviceName = "Mystery"
    other.identifierInformation.canonicIds.canonicId.add(id="cid-other")
    return device_list.SerializeToString().hex()


async def test_list_devices_maps_protobuf(secrets: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    nbe = fork_module("NovaApi.ListDevices.nbe_list_devices")
    calls: list[dict[str, Any]] = []

    async def fake_request(**kwargs: Any) -> str:
        calls.append(kwargs)
        return _device_list_hex()

    monkeypatch.setattr(nbe, "async_request_device_list", fake_request)
    backend = GoogleBackend(GatewaySettings(secrets_path=secrets))
    await backend.start()
    try:
        assert backend.auth_state() is AuthState.OK
        devices = {d.id: d for d in await backend.list_devices()}
    finally:
        await backend.stop()
    assert calls[0]["namespace"] == ""
    keys = devices["cid-keys"]
    assert (keys.name, keys.type, keys.manufacturer, keys.model) == (
        "House keys",
        "keys",
        "Chipolo",
        "One",
    )
    assert keys.paired_at == datetime.fromtimestamp(1_700_000_000, UTC)
    assert devices["cid-other"].type == "unknown"


async def test_list_devices_failure_maps_to_upstream_error(
    secrets: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    nbe = fork_module("NovaApi.ListDevices.nbe_list_devices")

    async def boom(**kwargs: Any) -> str:
        raise TimeoutError("boom")

    monkeypatch.setattr(nbe, "async_request_device_list", boom)
    backend = GoogleBackend(GatewaySettings(secrets_path=secrets))
    await backend.start()
    try:
        with pytest.raises(ProblemError) as err:
            await backend.list_devices()
    finally:
        await backend.stop()
    assert err.value.code is ProblemCode.UPSTREAM_ERROR


async def test_list_devices_timeout_is_upstream_error(
    secrets: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    nbe = fork_module("NovaApi.ListDevices.nbe_list_devices")

    async def hang(**kwargs: Any) -> str:
        await asyncio.sleep(30)
        return ""

    monkeypatch.setattr(nbe, "async_request_device_list", hang)
    backend = GoogleBackend(GatewaySettings(secrets_path=secrets, devices_timeout_s=0.05))
    await backend.start()
    try:
        with pytest.raises(ProblemError) as err:
            await backend.list_devices()
    finally:
        await backend.stop()
    assert err.value.code is ProblemCode.UPSTREAM_ERROR


async def test_list_devices_unknown_exception_is_internal_error(
    secrets: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    nbe = fork_module("NovaApi.ListDevices.nbe_list_devices")

    async def boom(**kwargs: Any) -> str:
        raise ValueError("boom")

    monkeypatch.setattr(nbe, "async_request_device_list", boom)
    backend = GoogleBackend(GatewaySettings(secrets_path=secrets))
    await backend.start()
    try:
        with pytest.raises(ProblemError) as err:
            await backend.list_devices()
    finally:
        await backend.stop()
    assert err.value.code is ProblemCode.INTERNAL_ERROR


def test_type_name() -> None:
    pb2 = fork_module("ProtoDecoders.DeviceUpdate_pb2")
    assert type_name(pb2, pb2.DEVICE_TYPE_BAG) == "DEVICE_TYPE_BAG"
    assert type_name(pb2, 99_999) is None
    assert type_name(pb2, True) is None
    assert type_name(pb2, None) is None


async def test_without_credentials_everything_is_auth_required(tmp_path: Path) -> None:
    backend = GoogleBackend(GatewaySettings(secrets_path=tmp_path / "none.json"))
    await backend.start()
    assert backend.auth_state() is AuthState.MISSING
    with pytest.raises(ProblemError) as err:
        await backend.list_devices()
    assert err.value.code is ProblemCode.AUTH_REQUIRED
    await backend.stop()


async def test_revoked_login_stays_revoked(secrets: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    nbe = fork_module("NovaApi.ListDevices.nbe_list_devices")

    async def revoked(**kwargs: Any) -> str:
        raise import_module("homeassistant.exceptions").ConfigEntryAuthFailed("revoked")

    monkeypatch.setattr(nbe, "async_request_device_list", revoked)
    backend = GoogleBackend(GatewaySettings(secrets_path=secrets))
    await backend.start()
    try:
        with pytest.raises(ProblemError) as err:
            await backend.list_devices()
        assert err.value.code is ProblemCode.AUTH_REQUIRED
        assert backend.auth_state() is AuthState.REVOKED
        assert backend.push_channel() is None
    finally:
        await backend.stop()
