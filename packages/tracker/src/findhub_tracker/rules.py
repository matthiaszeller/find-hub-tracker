"""Pure rules: movement detection and the health/alert state machine."""

from collections.abc import Mapping
from datetime import datetime
from enum import StrEnum
from typing import Final

from findhub_contract import (
    BAD_RESPONSE_CODE,
    UNREACHABLE_CODE,
    AuthState,
    Health,
    HealthStatus,
    ProblemCode,
)

from findhub_tracker.domain import (
    AuthRequired,
    AuthRestored,
    DomainEvent,
    GatewayDown,
    GatewayRecovered,
    LocateFailing,
    LocateRecovered,
    LocationFix,
    Moved,
)
from findhub_tracker.geo import haversine_m


class LocatePolicy(StrEnum):
    """What the tracker does with a failed locate of one device."""

    COUNT = "count"
    """Counts towards ``locate_fail_threshold``."""
    COUNT_AND_REFRESH = "count_and_refresh"
    """Counts, and the next device listing asks the gateway to refresh its list."""
    ALERT_NOW = "alert_now"
    """``LocateFailing`` at the first occurrence."""
    HEALTH_PATH = "health_path"
    """Not a per-device failure: the health rules (``/health``) own it."""


# Code of failures inside the tracker itself (not the gateway), e.g. a bug in locate handling.
TRACKER_ERROR_CODE: Final = "tracker_error"

# One row per ``ProblemCode`` (see "Errors" in gateway-api.md) plus the client-side
# ``unreachable`` and ``bad_response`` and the tracker's own ``tracker_error``.
# Codes not listed here are unknown future codes and count.
LOCATE_POLICY: Final[Mapping[str, LocatePolicy]] = {
    ProblemCode.UNAUTHORIZED: LocatePolicy.ALERT_NOW,
    ProblemCode.DEVICE_NOT_FOUND: LocatePolicy.COUNT_AND_REFRESH,
    ProblemCode.INVALID_REQUEST: LocatePolicy.COUNT,
    ProblemCode.UPSTREAM_ERROR: LocatePolicy.COUNT,
    ProblemCode.AUTH_REQUIRED: LocatePolicy.HEALTH_PATH,
    ProblemCode.PUSH_UNAVAILABLE: LocatePolicy.HEALTH_PATH,
    ProblemCode.LOCATE_TIMEOUT: LocatePolicy.COUNT,
    ProblemCode.DECRYPT_FAILED: LocatePolicy.ALERT_NOW,
    ProblemCode.INTERNAL_ERROR: LocatePolicy.COUNT,
    UNREACHABLE_CODE: LocatePolicy.COUNT,
    BAD_RESPONSE_CODE: LocatePolicy.COUNT,
    TRACKER_ERROR_CODE: LocatePolicy.COUNT,
}


def locate_policy(code: str) -> LocatePolicy:
    """The policy for a locate error code; unknown codes count."""
    return LOCATE_POLICY.get(code, LocatePolicy.COUNT)


def movement(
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


def locatable(health: Health | None) -> bool:
    """Whether a health answer allows locating: present, auth ok, gateway not down/degraded."""
    return (
        health is not None
        and health.auth.state is AuthState.OK
        and health.status not in (HealthStatus.DOWN, HealthStatus.DEGRADED)
    )


class HealthRules:
    """In-memory state machine turning gateway health and locate results into events.

    State is not persisted; after a restart an alert may fire once more.
    """

    def __init__(
        self, *, locate_fail_threshold: int = 3, gateway_down_after_cycles: int = 2
    ) -> None:
        """Create the state machine.

        Args:
            locate_fail_threshold: Consecutive counted errors before ``LocateFailing``.
            gateway_down_after_cycles: Consecutive unhealthy cycles before ``GatewayDown``.
        """
        self._fail_threshold = locate_fail_threshold
        self._down_after = gateway_down_after_cycles
        self._auth_required = False
        self._unhealthy_now = False
        self._unhealthy_cycles = 0
        self._down_since: datetime | None = None
        self._gateway_down = False
        self._errors: dict[str, int] = {}
        self._failing: set[str] = set()

    def on_cycle_health(
        self, health: Health | None, at: datetime, *, devices_error: str | None = None
    ) -> list[DomainEvent]:
        """Feed one cycle's health result.

        Args:
            health: The gateway health, or ``None`` if the gateway was unreachable.
            at: Cycle time.
            devices_error: Problem code if listing devices failed this cycle; counts as an
                unhealthy cycle when the health itself was fine.

        Returns:
            Events raised by this cycle (edges only).
        """
        events: list[DomainEvent] = []
        if health is None:
            self._unhealthy(at, "gateway unreachable", events)
            return events

        if health.auth.state is not AuthState.OK:
            self._unhealthy_now = False
            self._unhealthy_cycles = 0
            if not self._auth_required:
                self._auth_required = True
                events.append(AuthRequired(at=at, state=health.auth.state.value))
            return events

        if self._auth_required:
            self._auth_required = False
            events.append(AuthRestored(at=at))

        if not locatable(health):
            self._unhealthy(at, f"gateway {health.status.value}", events)
            return events
        if devices_error is not None:
            self._unhealthy(at, f"device list failed ({devices_error})", events)
            return events

        self._unhealthy_now = False
        self._unhealthy_cycles = 0
        if self._gateway_down:
            assert self._down_since is not None
            events.append(GatewayRecovered(at=at, down_since=self._down_since))
            self._gateway_down = False
            self._down_since = None
        return events

    def _unhealthy(self, at: datetime, reason: str, events: list[DomainEvent]) -> None:
        self._unhealthy_now = True
        self._unhealthy_cycles += 1
        if self._unhealthy_cycles == 1 and not self._gateway_down:
            self._down_since = at
        if self._unhealthy_cycles >= self._down_after and not self._gateway_down:
            self._gateway_down = True
            assert self._down_since is not None
            events.append(GatewayDown(at=at, reason=reason))

    def on_locate_ok(self, device_id: str, device_name: str, at: datetime) -> list[DomainEvent]:
        """Record a successful locate.

        Returns:
            ``LocateRecovered`` if the device was failing, else nothing.
        """
        self._errors.pop(device_id, None)
        if device_id in self._failing:
            self._failing.discard(device_id)
            return [LocateRecovered(at=at, device_id=device_id, device_name=device_name)]
        return []

    def on_locate_error(
        self, device_id: str, device_name: str, code: str, at: datetime
    ) -> list[DomainEvent]:
        """Record a failed locate.

        Args:
            device_id: The device.
            device_name: Display name for the event.
            code: Problem code of the failure.
            at: Event time.

        Returns:
            ``LocateFailing`` on the edge (threshold reached, or an ``ALERT_NOW`` code).
        """
        policy = locate_policy(code)
        if policy is LocatePolicy.HEALTH_PATH:
            return []
        count = self._errors.get(device_id, 0) + 1
        self._errors[device_id] = count
        if device_id in self._failing:
            return []
        if policy is LocatePolicy.ALERT_NOW or count >= self._fail_threshold:
            self._failing.add(device_id)
            return [
                LocateFailing(
                    at=at,
                    device_id=device_id,
                    device_name=device_name,
                    code=code,
                    consecutive=count,
                )
            ]
        return []

    def should_locate(self) -> bool:
        """Whether locating makes sense this cycle (auth ok and gateway healthy)."""
        return not self._auth_required and not self._unhealthy_now
