from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from findhub_contract import (
    DEFAULT_LOCATE_TIMEOUT_S,
    PROBLEM_STATUS,
    AuthState,
    Device,
    Health,
    HealthStatus,
    LocateRequest,
    LocationReport,
    ProblemCode,
    ReportSource,
    ReportStatus,
)


def test_unknown_enum_values_become_unknown() -> None:
    health = Health.model_validate(
        {
            "status": "melting",
            "version": "1",
            "auth": {"state": "weird"},
            "push": {"connected": True},
        }
    )
    assert health.status is HealthStatus.UNKNOWN
    assert health.auth.state is AuthState.UNKNOWN
    report = LocationReport.model_validate(
        {
            "observed_at": "2026-12-19T13:51:40Z",
            "latitude": None,
            "longitude": None,
            "source": "x",
            "status": "y",
        }
    )
    assert report.source is ReportSource.UNKNOWN
    assert report.status is ReportStatus.UNKNOWN


def test_unknown_fields_ignored() -> None:
    device = Device.model_validate({"id": "a", "name": "n", "future": 1})
    assert device.type == "unknown"
    assert not hasattr(device, "future")


def test_naive_datetime_rejected() -> None:
    with pytest.raises(ValidationError):
        Device.model_validate({"id": "a", "name": "n", "paired_at": datetime(2026, 1, 1)})
    with pytest.raises(ValidationError):
        Device.model_validate({"id": "a", "name": "n", "paired_at": "2026-01-01T00:00:00"})


def test_serialization_emits_z_seconds_precision() -> None:
    tz = timezone(timedelta(hours=2))
    device = Device(id="a", name="n", paired_at=datetime(2026, 12, 19, 16, 3, 22, 999, tz))
    assert device.model_dump(mode="json")["paired_at"] == "2026-12-19T14:03:22Z"
    assert '"paired_at":"2026-12-19T14:03:22Z"' in device.model_dump_json()
    parsed = Device.model_validate_json(device.model_dump_json())
    assert parsed.paired_at == datetime(2026, 12, 19, 14, 3, 22, tzinfo=UTC)


def test_frozen() -> None:
    device = Device(id="a", name="n")
    with pytest.raises(ValidationError):
        device.name = "x"  # type: ignore[misc]


def test_locate_request_bounds() -> None:
    assert LocateRequest().timeout_s == DEFAULT_LOCATE_TIMEOUT_S
    for bad in (4, 121):
        with pytest.raises(ValidationError):
            LocateRequest(timeout_s=bad)


def test_battery_bounds() -> None:
    with pytest.raises(ValidationError):
        LocationReport(
            observed_at=datetime.now(UTC),
            latitude=0,
            longitude=0,
            source=ReportSource.OWN,
            status=ReportStatus.LAST_KNOWN,
            battery_pct=101,
        )


def test_problem_status_covers_every_code() -> None:
    assert set(PROBLEM_STATUS) == set(ProblemCode)
    assert PROBLEM_STATUS[ProblemCode.LOCATE_TIMEOUT] == 504
    assert PROBLEM_STATUS[ProblemCode.PUSH_UNAVAILABLE] == 503
