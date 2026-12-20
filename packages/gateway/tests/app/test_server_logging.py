import logging
import time
from collections.abc import Iterator

import pytest

from findhub_gateway.app.server import setup_logging


@pytest.fixture
def restore_root_logger() -> Iterator[None]:
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    root.handlers.clear()
    yield
    root.handlers[:] = handlers
    root.setLevel(level)


@pytest.mark.usefixtures("restore_root_logger")
def test_setup_logging_formats_in_utc() -> None:
    logging.getLogger().handlers.clear()  # pytest adds its own after the fixture ran
    setup_logging("info")
    handler = logging.getLogger().handlers[0]
    assert handler.formatter is not None
    assert handler.formatter.converter is time.gmtime
    assert logging.getLogger().level == logging.INFO
