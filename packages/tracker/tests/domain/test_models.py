"""The domain models and their conversions from gateway models."""

from datetime import UTC, datetime

from findhub_contract import Device, LocationReport, ReportSource, ReportStatus

from findhub_tracker.domain.models import LocationFix, TrackedDevice

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def test_fix_from_report() -> None:
    r = LocationReport(
        observed_at=datetime(2026, 1, 1, tzinfo=UTC),
        latitude=1.0,
        longitude=2.0,
        accuracy_m=5.0,
        source=ReportSource.NETWORK,
        status=ReportStatus.CROWDSOURCED,
        battery_pct=40,
    )
    f = LocationFix.from_report(r, device_id="d1", received_at=T0)
    assert (f.device_id, f.source, f.status, f.battery_pct) == ("d1", "network", "crowdsourced", 40)
    assert f.received_at == T0
    assert f.has_coordinates


def test_fix_without_coordinates() -> None:
    fix = LocationFix(
        device_id="d1", observed_at=T0, received_at=T0, latitude=1.0, source="own", status="ok"
    )
    assert not fix.has_coordinates


def test_device_from_listing_sets_both_timestamps() -> None:
    d = TrackedDevice.from_listing(Device(id="d1", name="Phone", manufacturer="Acme"), listed_at=T0)
    assert (d.id, d.name, d.manufacturer, d.model) == ("d1", "Phone", "Acme", None)
    assert d.first_seen_at == d.last_listed_at == T0
