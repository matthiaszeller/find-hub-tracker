import logging

import pytest

from findhub_tracker.adapters.log_notifier import LogNotifier
from findhub_tracker.domain.notifications import Notification


async def test_log_notifier_levels(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="findhub_tracker.notify")
    notifier = LogNotifier()
    await notifier.send(Notification("a", "b", priority="high"))
    await notifier.send(Notification("c", "d"))
    levels = [r.levelno for r in caplog.records if r.name == "findhub_tracker.notify"]
    assert levels == [logging.WARNING, logging.INFO]
