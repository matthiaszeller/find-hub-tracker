"""Compose the ``/v1/health`` body."""

from findhub_contract import AuthHealth, AuthState, Health, HealthStatus, PushHealth

from findhub_gateway.services.watchdog import PushWatchdog


def compose_health(auth: AuthState, watchdog: PushWatchdog | None, version: str) -> Health:
    """Auth not ok or no watchdog -> down; otherwise the watchdog's push status."""
    if auth is not AuthState.OK or watchdog is None:
        restarts = watchdog.push_health().restarts if watchdog is not None else 0
        push = PushHealth(connected=False, restarts=restarts)
        status = HealthStatus.DOWN
    else:
        push = watchdog.push_health()
        status = watchdog.status()
    return Health(status=status, version=version, auth=AuthHealth(state=auth), push=push)
