from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from findhub_gateway.google.bootstrap import fork_module, load_fork


@pytest.fixture(scope="session")
def fork(tmp_path_factory: pytest.TempPathFactory):  # type: ignore[no-untyped-def]
    """The loaded fork ``main`` module, secrets path in a temp dir (never real secrets)."""
    secrets = Path(tmp_path_factory.mktemp("secrets")) / "secrets.json"
    return load_fork(secrets)


class FakeReceiver:
    """Stands in for ``FcmReceiverHA``: records registrations, never touches the network."""

    def __init__(self) -> None:
        self.callbacks: dict[str, Callable[[str, str], None]] = {}
        self.snapshots: dict[str, dict[str, Any]] = {
            "": {"healthy": True, "supervisor_running": True, "seconds_since_last_activity": 2.5}
        }
        self.nudges: list[str] = []
        self.stopped = 0

    async def async_register_for_location_updates(
        self, device_id: str, callback: Callable[[str, str], None]
    ) -> str | None:
        self.callbacks[device_id] = callback
        return "token"

    async def async_unregister_for_location_updates(self, device_id: str) -> None:
        self.callbacks.pop(device_id, None)

    def get_health_snapshots(self) -> dict[str, dict[str, Any]]:
        return self.snapshots

    def nudge_retry(self, entry_id: str) -> bool:
        self.nudges.append(entry_id)
        return True

    async def async_stop(self, timeout: float = 5.0) -> None:  # noqa: ASYNC109  # noqa: ASYNC109
        self.stopped += 1


@pytest.fixture(autouse=True)
def fake_receiver(fork: Any, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeReceiver]:
    """Replace the fork's FCM setup so no test starts a real receiver."""
    receiver = FakeReceiver()

    async def setup(cache: object) -> FakeReceiver:
        return receiver

    monkeypatch.setattr(fork, "_setup_fcm_receiver", setup)
    yield receiver
    fork_module(
        "NovaApi.ExecuteAction.LocateTracker.location_request"
    ).unregister_fcm_receiver_provider()
