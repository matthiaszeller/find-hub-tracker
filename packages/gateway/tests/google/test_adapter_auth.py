"""``GoogleBackend.auth_state`` does not hot-reload credentials."""

import json
from pathlib import Path

from findhub_contract import AuthState
from findhub_gateway.google.adapter import GoogleBackend
from findhub_gateway.settings import GatewaySettings


async def test_auth_state_frozen_when_start_skipped(tmp_path: Path) -> None:
    path = tmp_path / "secrets.json"
    backend = GoogleBackend(GatewaySettings(secrets_path=path))
    await backend.start()
    assert backend.auth_state() is AuthState.MISSING
    path.write_text(json.dumps({"aas_token": "a", "shared_key": "k"}))
    assert backend.auth_state() is AuthState.MISSING
