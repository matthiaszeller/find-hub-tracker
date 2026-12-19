"""CLI tests: ``main([...])`` against a temp SQLite file."""

import csv
import functools
import io
import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from findhub_contract import GatewayClient

from findhub_tracker import cli
from findhub_tracker.cli import main
from findhub_tracker.domain import DeviceInfo, LocationFix
from findhub_tracker.store import Store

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

    transport = httpx.MockTransport(refuse)
    monkeypatch.setattr(cli, "GatewayClient", functools.partial(GatewayClient, transport=transport))
    assert main(["status"]) == 0
    assert "gateway: unreachable" in capsys.readouterr().out


def test_status_gateway_ok(
    db: Store, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    body = {
        "status": "ok",
        "version": "1",
        "auth": {"state": "ok"},
        "push": {"connected": True},
    }
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json=body))
    monkeypatch.setattr(cli, "GatewayClient", functools.partial(GatewayClient, transport=transport))
    assert main(["status"]) == 0
    assert "gateway: ok (auth ok)" in capsys.readouterr().out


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
    assert tuple(rows[0]) == cli._EXPORT_COLUMNS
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
