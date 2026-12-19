import logging
from datetime import UTC, datetime

import pytest

from findhub_tracker.domain import (
    AuthRequired,
    AuthRestored,
    GatewayDown,
    GatewayRecovered,
    LocateFailing,
    LocateRecovered,
    LocationFix,
    Moved,
)
from findhub_tracker.notify import (
    LogNotifier,
    Notification,
    build_notifier,
    notification_for,
)
from findhub_tracker.settings import TrackerSettings

AT = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def _fix(lat: float, lon: float) -> LocationFix:
    return LocationFix("d1", AT, AT, lat, lon, None, 10, "crowdsourced", "semantic", None, None)


def test_moved() -> None:
    n = notification_for(
        Moved(AT, "d1", "Keys", _fix(1.0, 2.0), _fix(48.5, 9.25), distance_m=1234.4)
    )
    assert n.title == "Keys moved"
    assert "1234 m" in n.body and "2026-01-01 12:00" in n.body
    assert n.priority == "normal"
    assert n.device_id == "d1"
    assert n.url == "https://www.google.com/maps?q=48.5,9.25"


def test_auth_required() -> None:
    n = notification_for(AuthRequired(AT, "needs_login"))
    assert n.priority == "high"
    assert n.body == "run findhub-auth on the host, then restart the gateway"


def test_auth_restored() -> None:
    assert notification_for(AuthRestored(AT)).priority == "low"


def test_gateway_down() -> None:
    n = notification_for(GatewayDown(AT, "unreachable"))
    assert n.priority == "high" and "unreachable" in n.body


def test_gateway_recovered() -> None:
    assert notification_for(GatewayRecovered(AT, AT)).priority == "low"


def test_locate_failing() -> None:
    n = notification_for(LocateFailing(AT, "d1", "Keys", "locate_timeout", 3))
    assert n.priority == "high" and n.device_id == "d1" and "Keys" in n.title


def test_locate_recovered() -> None:
    n = notification_for(LocateRecovered(AT, "d1", "Keys"))
    assert n.priority == "low" and n.device_id == "d1"


async def test_log_notifier_levels(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="findhub_tracker.notify")
    notifier = LogNotifier()
    await notifier.send(Notification("a", "b", priority="high"))
    await notifier.send(Notification("c", "d"))
    levels = [r.levelno for r in caplog.records if r.name == "findhub_tracker.notify"]
    assert levels == [logging.WARNING, logging.INFO]


def test_build_notifier() -> None:
    assert isinstance(build_notifier(TrackerSettings(_env_file=None)), LogNotifier)
