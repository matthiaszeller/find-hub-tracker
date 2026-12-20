"""Mapping and push parsing against real anonymized fork captures (``fixtures/fork-*``)."""

import json
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from findhub_contract import ReportStatus

from findhub_gateway.google.bootstrap import fork_module
from findhub_gateway.google.fcm import FcmPushChannel
from findhub_gateway.google.mapping import device_from_row, report_from_row, type_name
from findhub_gateway.google.session import GoogleSession

FIXTURES = Path(__file__).parent / "fixtures"
CAPTURES = sorted(p for p in FIXTURES.glob("fork-*") if p.is_dir())
SKIP = "no live capture yet: run scripts/capture_fixtures.py"

pytestmark = pytest.mark.skipif(not CAPTURES, reason=SKIP)


def _load(directory: Path, name: str) -> Any:
    return json.loads((directory / name).read_text(encoding="utf-8"))


@pytest.fixture(params=CAPTURES or [None], ids=lambda p: p.name if p else "none")
def capture(request: pytest.FixtureRequest) -> Path:
    if request.param is None:
        pytest.skip(SKIP)
    return Path(request.param)


def test_manifest_tag_equals_pinned_tag(capture: Path, capture_script: ModuleType) -> None:
    manifest = _load(capture, "manifest.json")
    assert manifest["fork_tag"] == capture_script.pinned_tag(), (
        "the fork was updated: re-run scripts/capture_fixtures.py"
    )
    assert capture.name == f"fork-{manifest['fork_tag']}"


def test_every_device_row_maps(capture: Path, fork: Any) -> None:
    rows = _load(capture, "devices.json")
    pb2 = fork_module("ProtoDecoders.DeviceUpdate_pb2")
    assert rows
    for row in rows:
        kind = type_name(pb2, row.get("device_type"))
        device = device_from_row(row, kind)
        assert device is not None, "device rows without an id are not skipped by the mapping"
        assert device.id == row["id"]
        assert device.name
        if row.get("device_type") is not None:
            assert kind is not None, f"unknown device_type {row['device_type']!r}"


def test_every_location_row_maps_or_is_skipped_by_rule(capture: Path) -> None:
    locations = _load(capture, "locations.json")
    for entry in locations.values():
        for row in entry["rows"]:
            report = report_from_row(row)
            if report is None:
                assert row.get("metadata_only") or row.get("last_seen") is None
            else:
                assert report.status is not ReportStatus.UNKNOWN, row.get("status")


def _parse(snapshots: Any, tmp_path: Path) -> Any:
    class Receiver:
        def get_health_snapshots(self) -> Any:
            return snapshots

    channel = FcmPushChannel(GoogleSession(tmp_path / "secrets.json", fork_log_level="WARNING"))
    channel._receiver = Receiver()
    return channel.snapshot()


def test_push_health_keys_snapshot_reads(capture: Path, tmp_path: Path, fork: Any) -> None:
    health = _load(capture, "push_health.json")
    # Right after start the receiver may not have registered entry "" yet (seen live):
    # snapshot() must then report unhealthy, which the watchdog's startup grace absorbs.
    early = health.get("after_start")
    if early is not None and "" not in early:
        assert _parse(early, tmp_path).healthy is False
    # Once running, entry "" must exist with the keys snapshot() reads.
    snapshots = health["at_end"]
    data = snapshots.get("")
    assert data, "no entry '' at the end of the capture: snapshot() would report push as down"
    for key in ("healthy", "supervisor_running", "seconds_since_last_activity"):
        assert key in data, f"snapshot() reads {key!r}, absent from the capture"
    parsed = _parse(snapshots, tmp_path)
    assert parsed.healthy is bool(data["healthy"])
    assert parsed.supervisor_running is bool(data["supervisor_running"])
    if health.get("became_healthy"):
        assert parsed.healthy is True
