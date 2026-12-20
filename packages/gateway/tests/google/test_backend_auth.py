"""``GoogleBackend.auth_state`` does not hot-reload credentials."""

import json
from pathlib import Path

import pytest
from findhub_contract import AuthState

from findhub_gateway.app.settings import GatewaySettings
from findhub_gateway.errors import ProblemError
from findhub_gateway.google.backend import GoogleBackend
from findhub_gateway.google.session import GoogleSession


async def test_auth_state_frozen_when_start_skipped(tmp_path: Path) -> None:
    path = tmp_path / "secrets.json"
    backend = GoogleBackend(GatewaySettings(secrets_path=path))
    await backend.start()
    assert backend.auth_state() is AuthState.MISSING
    path.write_text(json.dumps({"aas_token": "a", "shared_key": "k"}))
    assert backend.auth_state() is AuthState.MISSING


def _write_ok(path: Path) -> None:
    path.write_text(json.dumps({"aas_token": "a", "shared_key": "k"}))


async def test_auth_state_is_read_once_at_start(tmp_path: Path) -> None:
    path = tmp_path / "secrets.json"
    _write_ok(path)
    backend = GoogleBackend(GatewaySettings(secrets_path=path))
    await backend.start()
    try:
        path.unlink()
        assert backend.auth_state() is AuthState.OK
        path.write_text("not json")
        assert backend.auth_state() is AuthState.OK
    finally:
        await backend.stop()


async def test_auth_state_ok_after_failed_channel_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def failing_open(self: GoogleSession) -> None:
        raise RuntimeError("fork failed to load")

    monkeypatch.setattr(GoogleSession, "open", failing_open)
    path = tmp_path / "secrets.json"
    _write_ok(path)
    backend = GoogleBackend(GatewaySettings(secrets_path=path))
    await backend.start()
    try:
        assert backend.auth_state() is AuthState.OK
    finally:
        await backend.stop()


async def test_auth_required_detail_names_restart(tmp_path: Path) -> None:
    backend = GoogleBackend(GatewaySettings(secrets_path=tmp_path / "none.json"))
    await backend.start()
    with pytest.raises(ProblemError) as caught:
        await backend.list_devices()
    assert caught.value.detail == "Run findhub-auth on the host, then restart the gateway"
