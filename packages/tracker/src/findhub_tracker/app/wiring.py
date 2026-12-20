"""Builds the tracker from settings and runs it."""

import asyncio
import signal

import httpx
from findhub_contract import GatewayClient

from findhub_tracker.adapters.heartbeat import Heartbeat
from findhub_tracker.adapters.log_notifier import LogNotifier
from findhub_tracker.app.settings import TrackerSettings
from findhub_tracker.domain.health import HealthRules
from findhub_tracker.persistence.database import (
    SessionFactory,
    create_engine,
    create_schema,
    create_session_factory,
)
from findhub_tracker.services.poll_cycle import PollCycle
from findhub_tracker.services.ports import Notifier
from findhub_tracker.services.retention import Retention
from findhub_tracker.services.scheduler import Scheduler


def build_notifier(settings: TrackerSettings) -> Notifier:
    """Build the notifier selected in settings."""
    match settings.notifier:
        case "log":
            return LogNotifier()


def build_gateway_client(settings: TrackerSettings) -> GatewayClient:
    """Build the gateway client with the configured URL, token and locate timeout."""
    token = settings.gateway_token.get_secret_value() if settings.gateway_token else None
    return GatewayClient.from_url(
        settings.gateway_url,
        token=token,
        locate_timeout_s=settings.locate_timeout_s,
    )


async def run_tracker(settings: TrackerSettings) -> None:
    """Run the tracker until SIGTERM or SIGINT."""
    engine = create_engine(settings.database_url)
    try:
        await create_schema(engine)
        await _serve(settings, create_session_factory(engine))
    finally:
        await engine.dispose()


async def _serve(settings: TrackerSettings, sessions: SessionFactory) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    gateway = build_gateway_client(settings)
    # The heartbeat gets its own client: the bearer token must never reach its URL.
    async with gateway, httpx.AsyncClient() as http:
        heartbeat = (
            Heartbeat(settings.healthchecks_url, http) if settings.healthchecks_url else None
        )
        cycle = PollCycle(
            client=gateway,
            sessions=sessions,
            notifier=build_notifier(settings),
            heartbeat=heartbeat,
            rules=HealthRules(
                locate_fail_threshold=settings.locate_fail_threshold,
                gateway_down_after_cycles=settings.gateway_down_after_cycles,
            ),
            retention=Retention(sessions, settings.retention_days),
            locate_concurrency=settings.locate_concurrency,
            move_threshold_m=settings.move_threshold_m,
        )
        scheduler = Scheduler(
            cycle=cycle,
            client=gateway,
            heartbeat=heartbeat,
            poll_interval_s=settings.poll_interval_s,
            retry_interval_s=settings.retry_interval_s,
        )
        await scheduler.run_forever(stop)
