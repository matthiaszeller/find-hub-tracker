"""Shared fixtures: block non-loopback network access and build domain objects."""

import ipaddress
import socket
import sys
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest

from findhub_tracker.persistence.database import (
    SessionFactory,
    create_engine,
    create_schema,
    create_session_factory,
)


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    real = socket.socket.connect

    def guarded(self: socket.socket, address: Any) -> None:
        if self.family in (socket.AF_INET, socket.AF_INET6):
            host = address[0]
            try:
                loopback = ipaddress.ip_address(host).is_loopback
            except ValueError:
                loopback = host == "localhost"
            if not loopback:
                raise OSError(f"network access blocked in tests: {address!r}")
        return real(self, address)

    monkeypatch.setattr(socket.socket, "connect", guarded)
    yield


@pytest.fixture
async def sessions() -> AsyncIterator[SessionFactory]:
    """Sessions on a fresh in-memory database with the schema created."""
    engine = create_engine("sqlite://")
    await create_schema(engine)
    yield create_session_factory(engine)
    await engine.dispose()


# Make ``tests/fakes.py`` importable as ``fakes`` under ``--import-mode=importlib``.
sys.path.insert(0, str(Path(__file__).parent))
