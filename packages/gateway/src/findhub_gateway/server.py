"""Process entry point."""

import logging

import uvicorn

from findhub_gateway.api import create_app
from findhub_gateway.backend import Backend
from findhub_gateway.fake import FakeGoogle
from findhub_gateway.settings import GatewaySettings


def build_backend(settings: GatewaySettings) -> Backend:
    """Choose the backend: ``fake`` -> ``FakeGoogle.demo()``; ``google`` arrives in P7."""
    if settings.gateway_backend == "fake":
        return FakeGoogle.demo()
    raise NotImplementedError("the google backend arrives in P7")


def main() -> None:
    """Configure logging and serve."""
    settings = GatewaySettings()
    logging.basicConfig(
        level=settings.log_level.upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    app = create_app(settings, build_backend(settings))
    uvicorn.run(app, host=settings.gateway_host, port=settings.gateway_port, log_config=None)
