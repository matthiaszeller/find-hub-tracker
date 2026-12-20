"""The push timeouts reach the right consumer."""

from findhub_gateway.app.settings import GatewaySettings
from findhub_gateway.app.wiring import assemble_services, watchdog_timings
from findhub_gateway.google.fcm import RECEIVER_STOP_TIMEOUT_S
from findhub_gateway.services.runtime import STOP_TIMEOUT_S

from ..fakes import FakeGoogle


def test_start_and_restart_timeouts_are_separate() -> None:
    settings = GatewaySettings(push_start_timeout_s=7, push_restart_timeout_s=11)
    assert assemble_services(FakeGoogle(), settings).start_timeout_s == 7
    assert watchdog_timings(settings).restart_timeout_s == 11


def test_stop_timeout_covers_the_receiver_stop() -> None:
    assert STOP_TIMEOUT_S > 2 * RECEIVER_STOP_TIMEOUT_S
