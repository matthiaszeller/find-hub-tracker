import pytest
from findhub_contract import MAX_LOCATE_TIMEOUT_S, MIN_LOCATE_TIMEOUT_S

from findhub_tracker.app.settings import TrackerSettings


def test_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("GATEWAY_URL", "GATEWAY_TOKEN", "POLL_INTERVAL_S", "HEALTHCHECKS_URL"):
        monkeypatch.delenv(name, raising=False)
    s = TrackerSettings(_env_file=None)
    assert s.gateway_url == "http://gateway:8080/v1"
    assert s.gateway_token is None
    assert s.poll_interval_s == 300
    assert s.retry_interval_s == 30
    assert s.notifier == "log"


def test_reads_env_names(monkeypatch: pytest.MonkeyPatch) -> None:
    env = {
        "GATEWAY_URL": "http://x/v1",
        "GATEWAY_TOKEN": "s3cret-value",
        "DATABASE_URL": "sqlite:///a.db",
        "POLL_INTERVAL_S": "30",
        "LOCATE_TIMEOUT_S": "20",
        "LOCATE_CONCURRENCY": "4",
        "MOVE_THRESHOLD_M": "250.5",
        "LOCATE_FAIL_THRESHOLD": "5",
        "GATEWAY_DOWN_AFTER_CYCLES": "3",
        "RETENTION_DAYS": "7",
        "HEALTHCHECKS_URL": "https://hc/abc",
        "NOTIFIER": "log",
        "LOG_LEVEL": "DEBUG",
    }
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    s = TrackerSettings(_env_file=None)
    assert s.gateway_url == "http://x/v1"
    assert s.gateway_token is not None and s.gateway_token.get_secret_value() == "s3cret-value"
    assert "s3cret-value" not in repr(s)
    assert (s.database_url, s.poll_interval_s, s.locate_timeout_s) == ("sqlite:///a.db", 30, 20)
    assert (s.locate_concurrency, s.move_threshold_m, s.locate_fail_threshold) == (4, 250.5, 5)
    assert (s.gateway_down_after_cycles, s.retention_days) == (3, 7)
    assert (s.healthchecks_url, s.log_level) == ("https://hc/abc", "DEBUG")


def test_retry_interval_env_and_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RETRY_INTERVAL_S", "5")
    assert TrackerSettings(_env_file=None).retry_interval_s == 5
    monkeypatch.setenv("RETRY_INTERVAL_S", "0")
    with pytest.raises(ValueError):
        TrackerSettings(_env_file=None)


@pytest.mark.parametrize("value", [0, MIN_LOCATE_TIMEOUT_S - 1, MAX_LOCATE_TIMEOUT_S + 1, 200])
def test_locate_timeout_out_of_range_fails(monkeypatch: pytest.MonkeyPatch, value: int) -> None:
    monkeypatch.setenv("LOCATE_TIMEOUT_S", str(value))
    with pytest.raises(ValueError):
        TrackerSettings(_env_file=None)


@pytest.mark.parametrize("value", [MIN_LOCATE_TIMEOUT_S, MAX_LOCATE_TIMEOUT_S])
def test_locate_timeout_bounds_are_accepted(monkeypatch: pytest.MonkeyPatch, value: int) -> None:
    monkeypatch.setenv("LOCATE_TIMEOUT_S", str(value))
    assert TrackerSettings(_env_file=None).locate_timeout_s == value
