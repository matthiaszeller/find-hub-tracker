"""Process entry point."""

import logging
import os
import signal
import time

import uvicorn

from findhub_gateway.api import create_app
from findhub_gateway.app.settings import GatewaySettings
from findhub_gateway.demo import DemoBackend
from findhub_gateway.services import Backend


def build_backend(settings: GatewaySettings) -> Backend:
    """Choose the backend: ``fake`` -> ``DemoBackend``; ``google`` -> ``GoogleBackend``."""
    if settings.gateway_backend == "fake":
        return DemoBackend()
    from findhub_gateway.google import GoogleBackend

    return GoogleBackend(settings)


def give_up() -> None:
    """Exit via SIGTERM so compose restarts the container (unhealthy alone never does)."""
    os.kill(os.getpid(), signal.SIGTERM)


def setup_logging(level: str) -> None:
    """Configure root logging with UTC timestamps (same as the tracker)."""
    logging.basicConfig(
        level=level.upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    for handler in logging.getLogger().handlers:
        if handler.formatter is not None:
            handler.formatter.converter = time.gmtime


def main() -> None:
    """Configure logging and serve."""
    settings = GatewaySettings()
    setup_logging(settings.log_level)
    app = create_app(settings, build_backend(settings), on_give_up=give_up)
    uvicorn.run(app, host=settings.gateway_host, port=settings.gateway_port, log_config=None)
