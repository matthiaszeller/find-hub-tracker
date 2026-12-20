from datetime import UTC, datetime, timedelta

import pytest
from findhub_contract import AuthHealth, AuthState, Health, HealthStatus, ProblemCode, PushHealth

from findhub_tracker.domain.events import (
    AuthRestored,
    GatewayAuthRequired,
    GatewayDown,
    GatewayRecovered,
    LocateFailing,
    LocateRecovered,
)
from findhub_tracker.domain.health import (
    HealthRules,
    LocatePolicy,
    is_healthy,
    is_locatable,
    locate_policy,
    skip_reason,
)

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def make_health(status: HealthStatus = HealthStatus.OK, auth: AuthState = AuthState.OK) -> Health:
    """Build a Health body."""
    return Health(
        status=status,
        version="test",
        auth=AuthHealth(state=auth),
        push=PushHealth(connected=True),
    )


OK = make_health()
DOWN = make_health(HealthStatus.DOWN)
DEGRADED = make_health(HealthStatus.DEGRADED)
NOAUTH = make_health(HealthStatus.DOWN, AuthState.REVOKED)


def t(n: int):
    return T0 + timedelta(minutes=n)


@pytest.mark.parametrize("bad", [None, DOWN, DEGRADED])
def test_gateway_down_after_two_cycles_once(bad) -> None:
    r = HealthRules()
    assert r.on_cycle_health(bad, t(0)) == []
    ev = r.on_cycle_health(bad, t(1))
    assert len(ev) == 1 and isinstance(ev[0], GatewayDown)
    for i in range(2, 12):
        assert r.on_cycle_health(bad, t(i)) == []
    rec = r.on_cycle_health(OK, t(20))
    assert rec == [GatewayRecovered(at=t(20), down_since=t(0))]
    assert r.on_cycle_health(OK, t(21)) == []


def test_single_blip_no_alert() -> None:
    r = HealthRules()
    assert r.on_cycle_health(None, t(0)) == []
    assert r.on_cycle_health(OK, t(1)) == []
    assert r.on_cycle_health(None, t(2)) == []  # counter was reset
    assert r.on_cycle_health(OK, t(3)) == []


def test_custom_down_threshold() -> None:
    r = HealthRules(gateway_down_after_cycles=3)
    assert r.on_cycle_health(None, t(0)) == []
    assert r.on_cycle_health(None, t(1)) == []
    assert isinstance(r.on_cycle_health(None, t(2))[0], GatewayDown)


def test_auth_edge_and_no_gateway_down() -> None:
    r = HealthRules()
    first = r.on_cycle_health(NOAUTH, t(0))
    assert first == [GatewayAuthRequired(at=t(0), state="revoked")]
    for i in range(1, 11):
        assert r.on_cycle_health(NOAUTH, t(i)) == []  # no duplicates, never GatewayDown
    assert r.on_cycle_health(OK, t(11)) == [AuthRestored(at=t(11))]


def test_auth_restored_but_still_degraded() -> None:
    r = HealthRules()
    r.on_cycle_health(NOAUTH, t(0))
    ev = r.on_cycle_health(DEGRADED, t(1))
    assert ev == [AuthRestored(at=t(1))]


@pytest.mark.parametrize(
    "code", ["locate_timeout", "upstream_error", "internal_error", "unreachable"]
)
def test_locate_failing_after_threshold_no_duplicates(code: str) -> None:
    r = HealthRules()
    events = []
    for i in range(10):
        events += r.on_locate_error("d1", "Phone", code, t(i))
    expected = LocateFailing(at=t(2), device_id="d1", device_name="Phone", code=code, consecutive=3)
    assert events == [expected]
    assert r.on_locate_ok("d1", "Phone", t(20)) == [
        LocateRecovered(at=t(20), device_id="d1", device_name="Phone")
    ]
    assert r.on_locate_ok("d1", "Phone", t(21)) == []


def test_success_resets_count() -> None:
    r = HealthRules()
    r.on_locate_error("d1", "P", "locate_timeout", t(0))
    r.on_locate_error("d1", "P", "locate_timeout", t(1))
    assert r.on_locate_ok("d1", "P", t(2)) == []  # not failing yet: no recovery event
    assert r.on_locate_error("d1", "P", "locate_timeout", t(3)) == []
    assert r.on_locate_error("d1", "P", "locate_timeout", t(4)) == []
    assert len(r.on_locate_error("d1", "P", "locate_timeout", t(5))) == 1


def test_mixed_counted_codes_accumulate() -> None:
    r = HealthRules(locate_fail_threshold=2)
    assert r.on_locate_error("d1", "P", "locate_timeout", t(0)) == []
    ev = r.on_locate_error("d1", "P", "upstream_error", t(1))
    assert isinstance(ev[0], LocateFailing) and ev[0].code == "upstream_error"


def test_decrypt_failed_immediate_once() -> None:
    r = HealthRules()
    ev = r.on_locate_error("d1", "P", "decrypt_failed", t(0))
    assert len(ev) == 1 and isinstance(ev[0], LocateFailing) and ev[0].consecutive == 1
    for i in range(1, 10):
        assert r.on_locate_error("d1", "P", "decrypt_failed", t(i)) == []
    assert r.on_locate_error("d1", "P", "locate_timeout", t(11)) == []  # already failing


@pytest.mark.parametrize("code", ["push_unavailable", "auth_required"])
def test_health_path_codes_are_not_counted(code: str) -> None:
    r = HealthRules()
    for i in range(10):
        assert r.on_locate_error("d1", "P", code, t(i)) == []
    assert r.on_locate_ok("d1", "P", t(11)) == []


def test_devices_are_independent() -> None:
    r = HealthRules(locate_fail_threshold=2)
    r.on_locate_error("a", "A", "locate_timeout", t(0))
    assert r.on_locate_error("b", "B", "locate_timeout", t(1)) == []
    assert len(r.on_locate_error("a", "A", "locate_timeout", t(2))) == 1


def test_devices_error_counts_towards_gateway_down_then_recovers() -> None:
    r = HealthRules()
    ok = make_health()
    assert r.on_cycle_health(ok, t(0), devices_error="upstream_error") == []
    events = r.on_cycle_health(ok, t(1), devices_error="upstream_error")
    assert [type(e) for e in events] == [GatewayDown]
    assert r.on_cycle_health(ok, t(2), devices_error="upstream_error") == []
    events = r.on_cycle_health(ok, t(3))
    assert [type(e) for e in events] == [GatewayRecovered]


def test_devices_error_while_auth_restored_still_emits_auth_restored() -> None:
    r = HealthRules()
    r.on_cycle_health(make_health(auth=AuthState.MISSING), t(0))
    events = r.on_cycle_health(make_health(), t(1), devices_error="upstream_error")
    assert [type(e) for e in events] == [AuthRestored]


def test_is_locatable() -> None:
    assert is_locatable(make_health())
    assert not is_locatable(None)
    assert not is_locatable(make_health(HealthStatus.DEGRADED))
    assert not is_locatable(make_health(auth=AuthState.REVOKED))


# The locate error policy: every ProblemCode, the client-side code, and an unknown code.
POLICY_ROWS = [
    ("unauthorized", LocatePolicy.ALERT_NOW),
    ("device_not_found", LocatePolicy.COUNT_AND_REFRESH),
    ("invalid_request", LocatePolicy.COUNT),
    ("upstream_error", LocatePolicy.COUNT),
    ("auth_required", LocatePolicy.HEALTH_PATH),
    ("push_unavailable", LocatePolicy.HEALTH_PATH),
    ("locate_timeout", LocatePolicy.COUNT),
    ("decrypt_failed", LocatePolicy.ALERT_NOW),
    ("internal_error", LocatePolicy.COUNT),
    ("unreachable", LocatePolicy.COUNT),
    ("bad_response", LocatePolicy.COUNT),
    ("tracker_error", LocatePolicy.COUNT),
    ("some_future_code", LocatePolicy.COUNT),
]


def test_policy_covers_every_problem_code() -> None:
    assert {code for code, _ in POLICY_ROWS} >= {c.value for c in ProblemCode}


@pytest.mark.parametrize(("code", "policy"), POLICY_ROWS)
def test_locate_policy_rows(code: str, policy: LocatePolicy) -> None:
    assert locate_policy(code) is policy
    r = HealthRules(locate_fail_threshold=3)
    events = [e for i in range(3) for e in r.on_locate_error("d1", "P", code, t(i))]
    match policy:
        case LocatePolicy.HEALTH_PATH:
            assert events == []
        case LocatePolicy.ALERT_NOW:
            assert [e.consecutive for e in events if isinstance(e, LocateFailing)] == [1]
        case _:
            assert [e.consecutive for e in events if isinstance(e, LocateFailing)] == [3]


def test_unknown_status_is_locatable_but_not_healthy() -> None:
    unknown = make_health(HealthStatus.UNKNOWN)
    assert is_locatable(unknown)
    assert not is_healthy(unknown)


def test_is_healthy() -> None:
    assert is_healthy(OK)
    assert not is_healthy(None)
    assert not is_healthy(DEGRADED)
    assert not is_healthy(NOAUTH)


@pytest.mark.parametrize(
    ("health", "reason"),
    [
        (None, "gateway unreachable"),
        (NOAUTH, "auth revoked"),
        (DEGRADED, "gateway degraded"),
        (DOWN, "gateway down"),
    ],
)
def test_skip_reason(health: Health | None, reason: str) -> None:
    assert skip_reason(health) == reason
