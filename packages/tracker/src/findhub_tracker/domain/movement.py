"""Movement detection between two location fixes."""

from datetime import datetime

from findhub_tracker.domain.events import Moved
from findhub_tracker.domain.geo import haversine_m
from findhub_tracker.domain.models import LocationFix


def detect_movement(
    prev: LocationFix | None,
    cur: LocationFix,
    *,
    device_name: str,
    threshold_m: float,
    at: datetime,
) -> Moved | None:
    """Detect a significant move between two fixes.

    Args:
        prev: The previous fix, if any.
        cur: The new fix.
        device_name: Display name for the event.
        threshold_m: Minimum distance in metres to count as a move.
        at: Event time.

    Returns:
        A ``Moved`` event if both fixes have coordinates, ``cur`` is newer, and the distance
        exceeds both the threshold and the sum of both accuracies (jitter guard); else ``None``.
    """
    if prev is None or not prev.has_coordinates or not cur.has_coordinates:
        return None
    if cur.observed_at <= prev.observed_at:
        return None
    assert prev.latitude is not None
    assert prev.longitude is not None
    assert cur.latitude is not None
    assert cur.longitude is not None
    d = haversine_m(prev.latitude, prev.longitude, cur.latitude, cur.longitude)
    if d <= threshold_m or d <= (prev.accuracy_m or 0) + (cur.accuracy_m or 0):
        return None
    return Moved(
        at=at,
        device_id=cur.device_id,
        device_name=device_name,
        previous=prev,
        current=cur,
        distance_m=d,
    )
