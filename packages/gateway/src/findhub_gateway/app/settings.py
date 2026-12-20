"""Gateway settings, read from the environment (no prefix)."""

from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class GatewaySettings(BaseSettings):
    """Environment-driven configuration; each field maps to the upper-case env name."""

    model_config = SettingsConfigDict(extra="ignore")

    secrets_path: Path = Path("/data/secrets/secrets.json")
    gateway_host: str = "0.0.0.0"
    gateway_port: int = 8080
    gateway_token: SecretStr | None = None
    gateway_backend: Literal["google", "fake"] = "google"
    max_concurrent_locates: int = 4
    device_cache_ttl_s: float = 300
    devices_timeout_s: float = 60
    push_check_interval_s: float = 15
    push_startup_grace_s: float = 60
    push_nudge_after_s: float = 60
    push_restart_after_s: float = 180
    push_start_timeout_s: float = 30
    push_restart_timeout_s: float = 30
    push_restart_backoff_max_s: float = 600
    push_exit_after_s: float = 900
    log_level: str = "INFO"
    fork_log_level: str = "WARNING"
