from datetime import timedelta

from findhub_tracker.services.clock import utcnow


def test_utcnow_is_aware_utc() -> None:
    assert utcnow().utcoffset() == timedelta(0)
