"""The one wall-clock helper: aware UTC, injectable where tests need to fix the time."""

from datetime import UTC, datetime


def utcnow() -> datetime:
    """Current time as aware UTC."""
    return datetime.now(UTC)
