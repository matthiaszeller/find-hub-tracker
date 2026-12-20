"""``GoogleBackend.auth_state`` does not hot-reload credentials."""

import json
from pathlib import Path

import pytest
from findhub_contract import AuthState
from httpx import ASGITransport, AsyncClient

from findhub_gateway.api import create_app
from findhub_gateway.app.settings import GatewaySettings
from findhub_gateway.app.wiring import build_google_backend, build_services
from findhub_gateway.errors import AUTH_REQUIRED_DETAIL
from findhub_gateway.google.session import GoogleSession


async def test_auth_state_frozen_when_start_skipped(tmp_path: Path) -> None:
    path = tmp_path / "secrets.json"
    backend = build_google_backend(GatewaySettings(secrets_path=path))
    await backend.start()
    assert backend.auth_state() is AuthState.MISSING
    path.write_text(json.dumps({"aas_token": "a", "shared_key": "k"}))
    assert backend.auth_state() is AuthState.MISSING


def _write_ok(path: Path) -> None:
    path.write_text(json.dumps({"aas_token": "a", "shared_key": "k"}))


async def test_auth_state_is_read_once_at_start(tmp_path: Path) -> None:
    path = tmp_path / "secrets.json"
    _write_ok(path)
    backend = build_google_backend(GatewaySettings(secrets_path=path))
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
    backend = build_google_backend(GatewaySettings(secrets_path=path))
    await backend.start()
    try:
        assert backend.auth_state() is AuthState.OK
    finally:
        await backend.stop()


@pytest.mark.parametrize(
    ("content", "state"),
    [
        (None, AuthState.MISSING),
        ({"aas_token": "a"}, AuthState.INCOMPLETE),
    ],
)
async def test_without_usable_credentials_http_says_auth_required(
    tmp_path: Path, content: dict[str, str] | None, state: AuthState
) -> None:
    path = tmp_path / "secrets.json"
    if content is not None:
        path.write_text(json.dumps(content))
    app = create_app(build_services(GatewaySettings(secrets_path=path)), token=None)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app), base_url="http://gw") as client,
    ):
        assert (await client.get("/v1/health")).json()["auth"]["state"] == state.value
        for response in (
            await client.get("/v1/devices"),
            await client.post("/v1/devices/d1/locate"),
        ):
            assert response.status_code == 503
            assert response.json()["code"] == "auth_required"
            assert response.json()["detail"] == AUTH_REQUIRED_DETAIL
    assert AUTH_REQUIRED_DETAIL == "Run findhub-auth on the host, then restart the gateway"
