from findhub_tracker.adapters.log_notifier import LogNotifier
from findhub_tracker.app.settings import TrackerSettings
from findhub_tracker.app.wiring import build_notifier


def test_build_notifier() -> None:
    assert isinstance(build_notifier(TrackerSettings(_env_file=None)), LogNotifier)
