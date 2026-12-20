"""Builds the tracker from settings and runs it."""

import asyncio
import signal

import httpx
from findhub_contract import GatewayClient

from findhub_tracker.adapters.heartbeat import Heartbeat
from findhub_tracker.adapters.log_notifier import LogNotifier
from findhub_tracker.app.settings import TrackerSettings
from findhub_tracker.persistence.database import (
    SessionFactory,
    create_engine,
    create_schema,
    create_session_factory,
)
from findhub_tracker.services.ports import Notifier
from findhub_tracker.services.service import TrackerService


def build_notifier(settings: TrackerSettings) -> Notifier:
    """Build the notifier selected in settings."""
    match settings.notifier:
        case "log":
            return LogNotifier()


def gateway_token(settings: TrackerSettings) -> str | None:
    """The gateway bearer token as plain text, or ``None`` if unset."""
    return settings.gateway_token.get_secret_value() if settings.gateway_token else None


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
    gateway = GatewayClient.from_url(
        settings.gateway_url,
        token=gateway_token(settings),
        locate_timeout_s=settings.locate_timeout_s,
    )
    # The heartbeat gets its own client: the bearer token must never reach its URL.
    async with gateway, httpx.AsyncClient() as http:
        heartbeat = (
            Heartbeat(settings.healthchecks_url, http) if settings.healthchecks_url else None
        )
        service = TrackerService(
            client=gateway,
            sessions=sessions,
            notifier=build_notifier(settings),
            heartbeat=heartbeat,
            settings=settings,
        )
        await service.run_forever(stop)
