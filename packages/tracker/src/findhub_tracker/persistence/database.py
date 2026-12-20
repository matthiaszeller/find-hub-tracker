"""Async SQLite engine, schema creation and session factory."""

import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from sqlalchemy import event
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool
from sqlmodel.ext.asyncio.session import AsyncSession

from findhub_tracker.domain import LocationFix
from findhub_tracker.errors import DatabaseMissing, UnsupportedDatabaseUrl

type SessionFactory = async_sessionmaker[AsyncSession]


def async_sqlite_url(url: str) -> URL:
    """Turn a ``sqlite://`` URL into the ``sqlite+aiosqlite://`` one the engine needs.

    Raises:
        UnsupportedDatabaseUrl: The URL names any other database.
    """
    try:
        parsed = make_url(url)
    except ArgumentError as exc:
        raise UnsupportedDatabaseUrl(f"DATABASE_URL is not a valid URL: {exc}") from exc
    if parsed.drivername not in ("sqlite", "sqlite+aiosqlite"):
        raise UnsupportedDatabaseUrl(
            f"DATABASE_URL must be a sqlite:// URL, not {parsed.drivername}://"
        )
    return parsed.set(drivername="sqlite+aiosqlite")


def _file_path(url: URL) -> Path | None:
    """The database file of ``url``, or ``None`` for an in-memory database."""
    return None if url.database in (None, "", ":memory:") else Path(url.database or "")


def create_engine(url: str) -> AsyncEngine:
    """Create an engine for a SQLite ``url``; every connection gets WAL and foreign keys.

    Nothing touches the disk until the first connection. Call ``dispose`` when done.
    """
    parsed = async_sqlite_url(url)
    # One shared connection keeps an in-memory database alive across sessions.
    pool = {"poolclass": StaticPool} if _file_path(parsed) is None else {}
    engine = create_async_engine(parsed, **pool)

    @event.listens_for(engine.sync_engine, "connect")
    def _pragmas(dbapi_conn: sqlite3.Connection, _record: object) -> None:
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    return engine


async def create_schema(engine: AsyncEngine) -> None:
    """Create the data directory of a file database and any missing tables."""
    path = _file_path(engine.url)
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
    async with engine.begin() as conn:
        # Importing the models registered both tables on the shared metadata.
        await conn.run_sync(LocationFix.metadata.create_all)


def create_session_factory(engine: AsyncEngine) -> SessionFactory:
    """A factory of sessions; objects stay readable after their transaction ended."""
    return async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


@asynccontextmanager
async def open_existing(url: str) -> AsyncIterator[SessionFactory]:
    """Open a database that must already exist, and dispose the engine on exit.

    Raises:
        DatabaseMissing: The database file does not exist (``run`` creates it).
    """
    engine = create_engine(url)
    try:
        path = _file_path(engine.url)
        if path is None:
            raise DatabaseMissing("an in-memory database cannot be read by a separate command")
        if not path.exists():
            raise DatabaseMissing(f"no database at {path}; start `findhub-tracker run` first")
        yield create_session_factory(engine)
    finally:
        await engine.dispose()
