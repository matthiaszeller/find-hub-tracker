"""The FastAPI app around already-built services."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

import findhub_gateway
from findhub_gateway.api.problems import register_problem_handlers
from findhub_gateway.api.routes import private, public
from findhub_gateway.services import GatewayServices


def create_app(services: GatewayServices, *, token: str | None) -> FastAPI:
    """Serve ``services``; ``token`` is the bearer token of the private routes, if any."""

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        async with services.running():
            yield

    app = FastAPI(title="Find Hub gateway", version=findhub_gateway.__version__, lifespan=lifespan)
    app.state.services = services
    app.state.token = token
    register_problem_handlers(app)
    app.include_router(public)
    app.include_router(private)
    return app
