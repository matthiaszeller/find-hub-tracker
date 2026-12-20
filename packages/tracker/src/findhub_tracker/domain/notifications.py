"""Notifications: the message type and the event-to-message mapping."""

from dataclasses import dataclass
from typing import Literal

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


@dataclass(frozen=True)
class Notification:
    """One push message."""

    title: str
    body: str
    priority: Literal["low", "normal", "high"] = "normal"
    device_id: str | None = None
    url: str | None = None  # e.g. a map link


def notification_for(event: DomainEvent) -> Notification:
    """Map a domain event to a notification."""
    match event:
        case Moved():
            cur = event.current
            return Notification(
                title=f"{event.device_name} moved",
                body=(f"Moved {event.distance_m:.0f} m, seen {cur.observed_at:%Y-%m-%d %H:%M} UTC"),
                priority="normal",
                device_id=event.device_id,
                url=f"https://www.google.com/maps?q={cur.latitude},{cur.longitude}",
            )
        case GatewayAuthRequired():
            return Notification(
                title="Google sign-in required",
                body="run findhub-auth on the host, then restart the gateway",
                priority="high",
            )
        case AuthRestored():
            return Notification(
                title="Google sign-in restored",
                body="The gateway can sign in again.",
                priority="low",
            )
        case GatewayDown():
            return Notification(
                title="Gateway down", body=f"Gateway unhealthy: {event.reason}", priority="high"
            )
        case GatewayRecovered():
            return Notification(
                title="Gateway recovered",
                body=f"Healthy again; down since {event.down_since:%Y-%m-%d %H:%M} UTC",
                priority="low",
            )
        case LocateFailing():
            return Notification(
                title=f"Cannot locate {event.device_name}",
                body=f"{event.consecutive} failures in a row, last error: {event.code}",
                priority="high",
                device_id=event.device_id,
            )
        case LocateRecovered():
            return Notification(
                title=f"{event.device_name} located again",
                body="Locating works again.",
                priority="low",
                device_id=event.device_id,
            )
