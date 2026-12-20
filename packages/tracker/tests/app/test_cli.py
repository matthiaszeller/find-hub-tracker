"""CLI tests: ``main([...])`` against a temp SQLite file."""

import asyncio
import contextlib
import csv
import io
import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from findhub_tracker.app import cli, commands, wiring
from findhub_tracker.app.cli import main
from findhub_tracker.app.settings import TrackerSettings
from findhub_tracker.domain.models import DeviceInfo, LocationFix
from findhub_tracker.persistence.store import Store

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def _fix(device_id: str, at: datetime, lat: float | None = 52.5) -> LocationFix:
    return LocationFix(
        device_id=device_id,
        observed_at=at,
        received_at=at + timedelta(seconds=5),
        latitude=lat,
        longitude=13.4 if lat is not None else None,
        altitude_m=None,
        accuracy_m=12.0,
        source="own",
        status="last_known",
        semantic_label=None,
        battery_pct=80,
    )


HEALTH_BODY = {
    "status": "ok",
    "version": "1",
    "auth": {"state": "ok"},
    "push": {"connected": True},
}


def _serve_http(
    monkeypatch: pytest.MonkeyPatch,
    *,
    gateway: Callable[[httpx.Request], httpx.Response],
    other: Callable[[httpx.Request], httpx.Response] = lambda r: httpx.Response(200),
) -> None:
    """Answer every httpx client the CLI builds from a handler: the gateway's has a base URL."""
    real = httpx.AsyncClient

    def build(**kwargs: Any) -> httpx.AsyncClient:
        handler = gateway if kwargs.get("base_url") else other
        return real(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", build)


@pytest.fixture
def db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Store:
    monkeypatch.chdir(tmp_path)  # no stray .env
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 't.db'}")
    store = Store.from_url(f"sqlite:///{tmp_path / 't.db'}")
    store.upsert_devices(
        [
            DeviceInfo("d1", "Keys", "tag", None, None, T0),
            DeviceInfo("d2", "Bag", "tag", None, None, T0),
            DeviceInfo("d3", "bag", "tag", None, None, T0),
        ]
    )
    store.save_fixes([_fix("d1", T0), _fix("d1", T0 + timedelta(hours=1)), _fix("d2", T0, None)])
    return store


def test_status_no_gateway(db: Store, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["status", "--no-gateway"]) == 0
    out = capsys.readouterr().out
    assert "gateway:" not in out
    assert "Keys  d1  last=2026-01-01T13:00:00Z" in out
    assert "52.50000,13.40000" in out
    assert "fixes=2" in out
    assert "no coordinates" in out


def test_status_gateway_unreachable(
    db: Store, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    _serve_http(monkeypatch, gateway=refuse)
    assert main(["status"]) == 0
    assert "gateway: unreachable" in capsys.readouterr().out


def test_status_gateway_ok(
    db: Store, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _serve_http(monkeypatch, gateway=lambda r: httpx.Response(200, json=HEALTH_BODY))
    assert main(["status"]) == 0
    assert "gateway: ok (auth ok)" in capsys.readouterr().out


async def test_bearer_token_reaches_the_gateway_but_never_the_heartbeat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gateway_requests: list[httpx.Request] = []
    heartbeat_requests: list[httpx.Request] = []

    def gateway(request: httpx.Request) -> httpx.Response:
        gateway_requests.append(request)
        if request.url.path.endswith("/health"):
            return httpx.Response(200, json=HEALTH_BODY)
        return httpx.Response(200, json={"devices": []})

    def heartbeat(request: httpx.Request) -> httpx.Response:
        heartbeat_requests.append(request)
        return httpx.Response(200)

    _serve_http(monkeypatch, gateway=gateway, other=heartbeat)
    settings = TrackerSettings(
        _env_file=None,
        gateway_url="http://gw/v1",
        gateway_token="s3cret",  # type: ignore[arg-type]
        healthchecks_url="https://hc.example/abc",
        database_url=f"sqlite:///{tmp_path / 't.db'}",
    )
    task = asyncio.create_task(wiring.run_tracker(settings))
    async with asyncio.timeout(2):
        while not heartbeat_requests:  # noqa: ASYNC110
            await asyncio.sleep(0.01)
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    assert all(r.url.host == "gw" for r in gateway_requests)
    assert {r.headers.get("authorization") for r in gateway_requests} == {"Bearer s3cret"}
    assert all(r.url.host == "hc.example" for r in heartbeat_requests)
    assert [str(r.url) for r in heartbeat_requests] == ["https://hc.example/abc"]
    assert "authorization" not in heartbeat_requests[0].headers


def test_history_by_name(db: Store, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["history", "keys", "--limit", "1"]) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 1
    assert lines[0].startswith("2026-01-01T13:00:00Z")


def test_history_ambiguous_name(db: Store, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["history", "BAG"]) == 2
    err = capsys.readouterr().err
    assert "d2" in err
    assert "d3" in err


def test_history_unknown_lists_candidates(db: Store, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["history", "nope"]) == 2
    assert "d1" in capsys.readouterr().err


def test_history_since(db: Store, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["history", "d1", "--since", "2026-01-01T12:30:00Z"]) == 0
    assert len(capsys.readouterr().out.strip().splitlines()) == 1


def test_export_csv(db: Store, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["export", "--format", "csv"]) == 0
    rows = list(csv.DictReader(io.StringIO(capsys.readouterr().out)))
    assert tuple(rows[0]) == commands.EXPORT_COLUMNS
    assert len(rows) == 3
    assert {r["device_name"] for r in rows} == {"Keys", "Bag"}


def test_export_json_to_file(db: Store, tmp_path: Path) -> None:
    out = tmp_path / "x.json"
    assert main(["export", "--format", "json", "--device", "Keys", "--out", str(out)]) == 0
    data = json.loads(out.read_text())
    assert len(data) == 2
    assert data[0]["observed_at"] == "2026-01-01T13:00:00Z"
    assert data[0]["received_at"] == "2026-01-01T13:00:05Z"
    assert data[0]["device_name"] == "Keys"


def test_export_ambiguous_device(db: Store) -> None:
    assert main(["export", "--device", "bag"]) == 2


def test_setup_logging_quiets_httpx(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("httpx", "httpcore"):  # restore after the test
        monkeypatch.setattr(logging.getLogger(name), "level", logging.NOTSET)
    cli._setup_logging("INFO")
    assert logging.getLogger("httpx").getEffectiveLevel() == logging.WARNING
    assert logging.getLogger("httpcore").getEffectiveLevel() == logging.WARNING
