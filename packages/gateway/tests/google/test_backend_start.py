"""``GoogleBackend.start`` survives a failing or hanging session open and recovers on restart."""

import json
from pathlib import Path
from typing import Any

import pytest
from findhub_contract import HealthStatus, ProblemCode
from httpx import ASGITransport, AsyncClient

from findhub_gateway.api.app import create_app
from findhub_gateway.app.settings import GatewaySettings
from findhub_gateway.app.wiring import build_google_backend, build_services, watchdog_timings
from findhub_gateway.errors import ProblemError
from findhub_gateway.google.bootstrap import fork_module
from findhub_gateway.google.session import GoogleSession
from findhub_gateway.services import PushWatchdog

from .conftest import FakeReceiver


@pytest.fixture
def secrets(tmp_path: Path, fork: Any, monkeypatch: pytest.MonkeyPatch) -> Path:
    token_cache = fork_module("Auth.token_cache")
    monkeypatch.setattr(token_cache, "_INSTANCES", {}, raising=False)
    monkeypatch.setitem(token_cache._STATE, "default_entry_id", None)
    path = tmp_path / "secrets.json"
    path.write_text(json.dumps({"aas_token": "a", "shared_key": "k"}))
    return path


class OpenSwitch:
    """Makes ``GoogleSession.open`` fail until ``failing`` is cleared."""

    failing = True


@pytest.fixture
def failing_open(monkeypatch: pytest.MonkeyPatch) -> OpenSwitch:
    switch = OpenSwitch()
    real_open = GoogleSession.open

    async def open_(self: GoogleSession) -> None:
        if switch.failing:
            raise RuntimeError("fork failed to load")
        await real_open(self)

    monkeypatch.setattr(GoogleSession, "open", open_)
    return switch


async def test_devices_internal_error_over_http_before_session_opened(
    secrets: Path, failing_open: OpenSwitch
) -> None:
    settings = GatewaySettings(secrets_path=secrets)
    app = create_app(build_services(settings), token=None)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app), base_url="http://gw") as client,
    ):
        response = await client.get("/v1/devices")
        assert response.status_code == 500
        assert response.json()["code"] == "internal_error"


async def test_open_failure_is_not_fatal_and_restart_recovers(
    secrets: Path, fake_receiver: FakeReceiver, failing_open: OpenSwitch
) -> None:
    backend = build_google_backend(GatewaySettings(secrets_path=secrets))
    await backend.start()  # does not raise

    channel = backend.push_channel()
    assert channel is not None
    assert not channel.snapshot().healthy
    with pytest.raises(ProblemError) as devices:
        await backend.list_devices()
    assert devices.value.code is ProblemCode.INTERNAL_ERROR
    with pytest.raises(ProblemError) as locate:
        await backend.locate("d1", "Keys")
    assert locate.value.code is ProblemCode.PUSH_UNAVAILABLE

    failing_open.failing = False
    await channel.restart()  # what the watchdog does
    assert channel.snapshot().healthy
    await backend.stop()


async def test_stopped_channel_locate_is_push_unavailable(
    secrets: Path, fake_receiver: FakeReceiver
) -> None:
    backend = build_google_backend(GatewaySettings(secrets_path=secrets))
    await backend.start()
    channel = backend.push_channel()
    assert channel is not None
    await channel.stop()
    with pytest.raises(ProblemError) as exc:
        await backend.locate("d1", "Keys")
    assert exc.value.code is ProblemCode.PUSH_UNAVAILABLE
    await backend.stop()


async def test_watchdog_gives_up_after_a_failed_start(
    secrets: Path, fake_receiver: FakeReceiver, failing_open: OpenSwitch
) -> None:
    backend = build_google_backend(GatewaySettings(secrets_path=secrets))
    await backend.start()
    clock = [0.0]
    gave_up: list[None] = []
    watchdog = PushWatchdog(
        backend.push_channel,
        watchdog_timings(GatewaySettings(secrets_path=secrets, push_startup_grace_s=0)),
        on_give_up=lambda: gave_up.append(None),
        mono=lambda: clock[0],
    )
    await watchdog.check_once()
    assert watchdog.status() is HealthStatus.DEGRADED
    clock[0] += 1000  # past push_exit_after_s
    await watchdog.check_once()
    assert watchdog.status() is HealthStatus.DOWN
    assert gave_up == [None]
    await backend.stop()
