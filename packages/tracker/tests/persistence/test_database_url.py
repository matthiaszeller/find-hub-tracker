"""``DATABASE_URL`` handling."""

import pytest

from findhub_tracker.errors import UnsupportedDatabaseUrl
from findhub_tracker.persistence.database import async_sqlite_url, create_engine


def test_sqlite_url_gets_the_async_driver() -> None:
    assert str(async_sqlite_url("sqlite:///data/t.db")) == "sqlite+aiosqlite:///data/t.db"
    assert str(async_sqlite_url("sqlite+aiosqlite://")) == "sqlite+aiosqlite://"


@pytest.mark.parametrize(
    "url", ["postgresql://u@h/db", "postgresql+asyncpg://u@h/db", "mysql://h/db", "nonsense"]
)
def test_other_databases_are_rejected(url: str) -> None:
    with pytest.raises(UnsupportedDatabaseUrl):
        create_engine(url)
