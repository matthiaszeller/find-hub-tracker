"""The one place that reads settings and builds the gateway's objects."""

import random
from collections.abc import Callable

from findhub_gateway.app.settings import GatewaySettings
from findhub_gateway.clock import utcnow
from findhub_gateway.demo import DemoBackend
from findhub_gateway.google import GoogleBackend, GoogleSession
from findhub_gateway.services import (
    Backend,
    DeviceCatalog,
    GatewayServices,
    LocateService,
    PushWatchdog,
    WatchdogTimings,
)


def build_google_backend(settings: GatewaySettings) -> GoogleBackend:
    """The real backend over the secrets file named in ``settings``."""
    session = GoogleSession(settings.secrets_path, fork_log_level=settings.fork_log_level)
    return GoogleBackend(session, devices_timeout_s=settings.devices_timeout_s)


def build_backend(settings: GatewaySettings) -> Backend:
    """Choose the backend: ``fake`` -> ``DemoBackend``; ``google`` -> ``GoogleBackend``."""
    if settings.gateway_backend == "fake":
        return DemoBackend(now=utcnow, rng=random.Random())
    return build_google_backend(settings)


def watchdog_timings(settings: GatewaySettings) -> WatchdogTimings:
    """The watchdog's share of ``settings``."""
    return WatchdogTimings(
        check_interval_s=settings.push_check_interval_s,
        startup_grace_s=settings.push_startup_grace_s,
        nudge_after_s=settings.push_nudge_after_s,
        restart_after_s=settings.push_restart_after_s,
        restart_timeout_s=settings.push_restart_timeout_s,
        restart_backoff_max_s=settings.push_restart_backoff_max_s,
        exit_after_s=settings.push_exit_after_s,
    )


def assemble_services(
    backend: Backend, settings: GatewaySettings, *, on_give_up: Callable[[], None] = lambda: None
) -> GatewayServices:
    """Build the services around ``backend``; ``on_give_up`` fires if push never recovers."""
    watchdog = PushWatchdog(backend.push_channel, watchdog_timings(settings), on_give_up=on_give_up)
    if (set_hook := getattr(backend, "set_push_failure_hook", None)) is not None:
        set_hook(watchdog.report_failure)  # optional: only the Google backend reports push errors
    catalog = DeviceCatalog(
        backend, ttl_s=settings.device_cache_ttl_s, timeout_s=settings.devices_timeout_s
    )
    locator = LocateService(
        backend,
        catalog,
        max_concurrent=settings.max_concurrent_locates,
        push_ready=watchdog.is_ready,
    )
    return GatewayServices(
        backend=backend,
        watchdog=watchdog,
        catalog=catalog,
        locator=locator,
        start_timeout_s=settings.push_restart_timeout_s,
    )


def build_services(
    settings: GatewaySettings, *, on_give_up: Callable[[], None] = lambda: None
) -> GatewayServices:
    """Everything the API serves from, built from ``settings``."""
    return assemble_services(build_backend(settings), settings, on_give_up=on_give_up)
