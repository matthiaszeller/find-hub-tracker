"""Pure rules and data: models, events, health and movement rules. No I/O."""

from findhub_tracker.domain.events import (
    AuthRestored,
    DomainEvent,
    GatewayAuthRequired,
    GatewayDown,
    GatewayRecovered,
    LocateFailing,
    LocateRecovered,
    Moved,
)
from findhub_tracker.domain.health import (
    TRACKER_ERROR_CODE,
    HealthRules,
    LocatePolicy,
    is_healthy,
    is_locatable,
    locate_policy,
    skip_reason,
)
from findhub_tracker.domain.models import LocationFix, TrackedDevice
from findhub_tracker.domain.movement import detect_movement
from findhub_tracker.domain.notifications import Notification, notification_for

__all__ = [
    "TRACKER_ERROR_CODE",
    "AuthRestored",
    "DomainEvent",
    "GatewayAuthRequired",
    "GatewayDown",
    "GatewayRecovered",
    "HealthRules",
    "LocateFailing",
    "LocatePolicy",
    "LocateRecovered",
    "LocationFix",
    "Moved",
    "Notification",
    "TrackedDevice",
    "detect_movement",
    "is_healthy",
    "is_locatable",
    "locate_policy",
    "notification_for",
    "skip_reason",
]
