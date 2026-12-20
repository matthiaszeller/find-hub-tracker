from datetime import UTC, datetime, timedelta

import pytest
from findhub_contract import LocationReport, ReportSource, ReportStatus

from findhub_tracker.domain.models import LocationFix, fix_from_report
from findhub_tracker.domain.movement import movement

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def make_fix(
    lat: float | None = 52.0,
    lon: float | None = 13.0,
    *,
    minutes: int = 0,
    accuracy: float | None = None,
    device_id: str = "d1",
) -> LocationFix:
    """Build a fix observed ``minutes`` after T0."""
    t = T0 + timedelta(minutes=minutes)
    return LocationFix(
        device_id=device_id,
        observed_at=t,
        received_at=t,
        latitude=lat,
        longitude=lon,
        altitude_m=None,
        accuracy_m=accuracy,
        source="own",
        status="last_known",
        semantic_label=None,
        battery_pct=None,
    )


# 0.001 degree latitude is about 111 m.
M = 0.001


@pytest.mark.parametrize(
    ("prev", "cur", "threshold", "moved"),
    [
        (None, make_fix(minutes=1), 50, False),
        (make_fix(), make_fix(52.0 + M, minutes=1), 50, True),
        (make_fix(), make_fix(52.0 + M, minutes=1), 200, False),  # below threshold
        (make_fix(lat=None, lon=None), make_fix(52.0 + M, minutes=1), 50, False),
        (make_fix(), make_fix(lat=None, lon=None, minutes=1), 50, False),
        (make_fix(minutes=5), make_fix(52.0 + M, minutes=5), 50, False),  # same time
        (make_fix(minutes=5), make_fix(52.0 + M, minutes=1), 50, False),  # older
        (make_fix(accuracy=100), make_fix(52.0 + M, minutes=1, accuracy=50), 50, False),  # jitter
        (make_fix(accuracy=30), make_fix(52.0 + M, minutes=1, accuracy=30), 50, True),
        (make_fix(), make_fix(52.0 + M, minutes=1, accuracy=200), 50, False),  # cur accuracy only
        (make_fix(accuracy=200), make_fix(52.0 + M, minutes=1), 50, False),  # prev accuracy only
    ],
)
def test_movement_table(
    prev: LocationFix | None, cur: LocationFix, threshold: float, moved: bool
) -> None:
    ev = movement(prev, cur, device_name="Phone", threshold_m=threshold, at=T0)
    assert (ev is not None) is moved
    if ev is not None and prev is not None:
        assert ev.device_name == "Phone"
        assert ev.previous is prev and ev.current is cur
        assert ev.distance_m == pytest.approx(111.2, abs=1.0)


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
    f = fix_from_report("d1", r, T0)
    assert (f.device_id, f.source, f.status, f.battery_pct) == ("d1", "network", "crowdsourced", 40)
    assert f.received_at == T0 and f.has_coordinates
    assert not make_fix(lat=None, lon=None).has_coordinates
