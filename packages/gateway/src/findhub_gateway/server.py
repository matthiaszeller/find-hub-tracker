"""Process entry point."""

import logging
import os
import signal

import uvicorn

from findhub_gateway.api import create_app
from findhub_gateway.backend import Backend
from findhub_gateway.fake import FakeGoogle
from findhub_gateway.settings import GatewaySettings


def build_backend(settings: GatewaySettings) -> Backend:
    """Choose the backend: ``fake`` -> ``FakeGoogle.demo()``; ``google`` -> ``GoogleBackend``."""
    if settings.gateway_backend == "fake":
        return FakeGoogle.demo()
    from findhub_gateway.google.adapter import GoogleBackend

    return GoogleBackend(settings)


def give_up() -> None:
    """Exit via SIGTERM so compose restarts the container (unhealthy alone never does)."""
    os.kill(os.getpid(), signal.SIGTERM)


def main() -> None:
    """Configure logging and serve."""
    settings = GatewaySettings()
    logging.basicConfig(
        level=settings.log_level.upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    app = create_app(settings, build_backend(settings), on_give_up=give_up)
    uvicorn.run(app, host=settings.gateway_host, port=settings.gateway_port, log_config=None)
