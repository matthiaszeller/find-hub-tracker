"""Compose the ``/v1/health`` body."""

from findhub_contract import AuthHealth, AuthState, Health, HealthStatus, PushHealth

from findhub_gateway.services.watchdog import PushWatchdog


def compose_health(auth: AuthState, watchdog: PushWatchdog, version: str) -> Health:
    """Auth not ok -> down; otherwise the watchdog's push status."""
    if auth is not AuthState.OK:
        push = PushHealth(connected=False, restarts=watchdog.push_health().restarts)
        status = HealthStatus.DOWN
    else:
        push = watchdog.push_health()
        status = watchdog.status()
    return Health(status=status, version=version, auth=AuthHealth(state=auth), push=push)
