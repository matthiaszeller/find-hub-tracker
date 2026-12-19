from pathlib import Path

import pytest
from findhub_gateway.google.bootstrap import load_fork


@pytest.fixture(scope="session")
def fork(tmp_path_factory: pytest.TempPathFactory):  # type: ignore[no-untyped-def]
    """The loaded fork ``main`` module, secrets path in a temp dir (never real secrets)."""
    secrets = Path(tmp_path_factory.mktemp("secrets")) / "secrets.json"
    return load_fork(secrets)
