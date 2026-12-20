"""Tracker settings, read from environment variables (no prefix)."""

from typing import Literal

from findhub_contract import (
    DEFAULT_LOCATE_TIMEOUT_S,
    MAX_LOCATE_TIMEOUT_S,
    MIN_LOCATE_TIMEOUT_S,
)
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class TrackerSettings(BaseSettings):
    """Tracker configuration; each field reads the upper-case env var of the same name."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    gateway_url: str = "http://gateway:8080/v1"
    gateway_token: SecretStr | None = None
    database_url: str = "sqlite:///data/tracker/tracker.db"
    poll_interval_s: float = 300
    retry_interval_s: float = Field(30, gt=0)
    locate_timeout_s: int = Field(
        DEFAULT_LOCATE_TIMEOUT_S, ge=MIN_LOCATE_TIMEOUT_S, le=MAX_LOCATE_TIMEOUT_S
    )
    locate_concurrency: int = 2
    move_threshold_m: float = 100
    locate_fail_threshold: int = 3
    gateway_down_after_cycles: int = 2
    retention_days: int = 90
    healthchecks_url: str | None = None
    notifier: Literal["log"] = "log"
    log_level: str = "INFO"
