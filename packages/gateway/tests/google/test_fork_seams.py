"""Every fork seam the gateway relies on must exist (a flat list; later phases append)."""

from typing import Any

import pytest

from findhub_gateway.google.bootstrap import fork_module


def test_main_register_file_cache(fork: Any) -> None:
    assert hasattr(fork, "_register_file_cache")


def test_main_clear_stale_adm_token(fork: Any) -> None:
    assert hasattr(fork, "_clear_stale_adm_token")


@pytest.mark.parametrize("name", ["_register_instance", "_set_default_entry_id"])
def test_token_cache_registry(fork: Any, name: str) -> None:
    assert hasattr(fork_module("Auth.token_cache"), name)


def test_async_request_device_list(fork: Any) -> None:
    assert hasattr(fork_module("NovaApi.ListDevices.nbe_list_devices"), "async_request_device_list")


@pytest.mark.parametrize("name", ["parse_device_list_protobuf", "get_devices_with_location"])
def test_decoder_device_list(fork: Any, name: str) -> None:
    assert hasattr(fork_module("ProtoDecoders.decoder"), name)


def test_spot_device_type(fork: Any) -> None:
    assert hasattr(fork_module("ProtoDecoders.DeviceUpdate_pb2"), "SpotDeviceType")


@pytest.mark.parametrize(
    "name",
    [
        "_RunOptions",
        "_RUN_OPTIONS",
        "_ensure_authenticated",
        "_clear_stale_tokens_for_reauth",
        "_register_file_cache",
        "_ensure_aas_token",
        "_deferred_writes",
        "_ensure_vault_keys",
        "_clear_stale_adm_token",
        "_setup_fcm_receiver",
        "_await_push_credentials",
        "_configure_cli_logging",
    ],
)
def test_main_auth_cli_seams(fork: Any, name: str) -> None:
    assert hasattr(fork, name)


def test_cli_process_env_name(fork: Any) -> None:
    assert hasattr(fork_module("KeyBackup.shared_key_retrieval"), "_ENV_CLI_PROCESS")


@pytest.mark.parametrize(
    "name",
    [
        "get_location_data_for_device",
        "register_fcm_receiver_provider",
        "unregister_fcm_receiver_provider",
        "FcmReceiverProtocol",
        "LocationRequestNotAcceptedError",
    ],
)
def test_location_request_seams(fork: Any, name: str) -> None:
    module = fork_module("NovaApi.ExecuteAction.LocateTracker.location_request")
    assert hasattr(module, name)


def test_location_request_stages(fork: Any) -> None:
    module = fork_module("NovaApi.ExecuteAction.LocateTracker.location_request")
    stages = module.LOCATION_REQUEST_NOT_ACCEPTED_STAGES
    assert {"no_fcm_token", "fcm_registration_failed"} <= stages


@pytest.mark.parametrize(
    "name",
    [
        "get_health_snapshots",
        "nudge_retry",
        "async_stop",
        "async_register_for_location_updates",
        "async_unregister_for_location_updates",
    ],
)
def test_fcm_receiver_methods(fork: Any, name: str) -> None:
    assert hasattr(fork_module("Auth.fcm_receiver_ha").FcmReceiverHA, name)


@pytest.mark.parametrize(
    ("module", "name"),
    [
        ("NovaApi.nova_request", "NovaError"),
        ("NovaApi.nova_request", "NovaAuthError"),
        ("NovaApi.nova_request", "NovaAuthPermanentError"),
        ("SpotApi.spot_request", "SpotError"),
        ("SpotApi.spot_request", "SpotAuthPermanentError"),
        ("Auth.token_retrieval", "InvalidAasTokenError"),
        ("NovaApi.ExecuteAction.LocateTracker.decrypt_locations", "DecryptionError"),
        ("NovaApi.ExecuteAction.LocateTracker.decrypt_locations", "SharedKeyMissingError"),
        ("NovaApi.ExecuteAction.LocateTracker.decrypt_locations", "OwnerKeyLookupTransientError"),
        ("SpotApi.GetEidInfoForE2eeDevices.get_eid_info_request", "SpotApiEmptyResponseError"),
        ("exceptions", "MissingTokenCacheError"),
        ("exceptions", "MissingNamespaceError"),
    ],
)
def test_fork_exception_classes(fork: Any, module: str, name: str) -> None:
    assert hasattr(fork_module(module), name)


def test_stub_config_entry_auth_failed(fork: Any) -> None:
    from importlib import import_module

    assert hasattr(import_module("homeassistant.exceptions"), "ConfigEntryAuthFailed")
