"""``ReceiverProxy`` and ``FcmPushChannel`` against a fake receiver."""

import asyncio
import threading
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from findhub_gateway.google import fcm
from findhub_gateway.google.bootstrap import fork_module
from findhub_gateway.google.fcm import FcmPushChannel, PushNotStartedError, ReceiverProxy
from findhub_gateway.google.session import GoogleSession

from .conftest import FakeReceiver


async def test_proxy_flags_push_from_a_worker_thread() -> None:
    receiver = FakeReceiver()
    proxy = ReceiverProxy(receiver)
    got: list[tuple[str, str]] = []
    assert await proxy.async_register_for_location_updates("d1", lambda i, p: got.append((i, p)))
    proxy.begin("d1")
    assert not proxy.push_seen("d1")
    thread = threading.Thread(target=receiver.callbacks["d1"], args=("d1", "payload"))
    thread.start()
    thread.join()
    assert proxy.push_seen("d1")
    assert got == [("d1", "payload")]
    proxy.begin("d1")
    assert not proxy.push_seen("d1")
    await proxy.async_unregister_for_location_updates("d1")
    assert "d1" not in receiver.callbacks


async def test_proxy_forwards_unknown_attributes() -> None:
    receiver = FakeReceiver()
    assert ReceiverProxy(receiver).get_health_snapshots() is receiver.snapshots


@pytest.fixture
async def channel(
    tmp_path: Path, fake_receiver: FakeReceiver, fork: Any, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[FcmPushChannel]:
    token_cache = fork_module("Auth.token_cache")
    monkeypatch.setattr(token_cache, "_INSTANCES", {}, raising=False)
    monkeypatch.setitem(token_cache._STATE, "default_entry_id", None)
    path = tmp_path / "secrets.json"
    path.write_text('{"aas_token": "a", "shared_key": "k"}')
    session = GoogleSession(path, fork_log_level="WARNING")
    await session.open()
    yield FcmPushChannel(session)
    await session.close()


async def test_start_installs_proxy_as_provider(
    channel: FcmPushChannel, fake_receiver: FakeReceiver
) -> None:
    await channel.start()
    state = fork_module("NovaApi.ExecuteAction.LocateTracker.location_request")._fcm_receiver_state
    assert state["getter"]("entry") is channel.proxy
    assert state["getter"]() is channel.proxy


async def test_snapshot_nudge_stop(channel: FcmPushChannel, fake_receiver: FakeReceiver) -> None:
    assert not channel.snapshot().healthy  # not started
    await channel.start()
    snap = channel.snapshot()
    assert (snap.healthy, snap.supervisor_running, snap.seconds_since_activity) == (True, True, 2.5)
    channel.nudge()
    assert fake_receiver.nudges == [""]
    fake_receiver.snapshots.clear()
    assert not channel.snapshot().healthy  # missing entry -> unhealthy
    await channel.stop()
    assert fake_receiver.stopped == 1


async def test_restart_stops_then_starts(
    channel: FcmPushChannel, fake_receiver: FakeReceiver
) -> None:
    await channel.start()
    first = channel.proxy
    await channel.restart()
    assert fake_receiver.stopped == 1
    assert channel.proxy is not first


async def test_stop_swallows_receiver_errors(
    channel: FcmPushChannel, fake_receiver: FakeReceiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def boom(timeout: float = 5.0) -> None:  # noqa: ASYNC109  # noqa: ASYNC109
        raise OSError("boom")

    monkeypatch.setattr(fake_receiver, "async_stop", boom)
    await channel.start()
    await channel.stop()


async def test_stop_is_bounded(
    channel: FcmPushChannel, fake_receiver: FakeReceiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def hang(timeout: float = 5.0) -> None:  # noqa: ASYNC109
        await asyncio.sleep(30)

    monkeypatch.setattr(fake_receiver, "async_stop", hang)
    monkeypatch.setattr(fcm, "RECEIVER_STOP_TIMEOUT_S", 0.05)
    await channel.start()
    await asyncio.wait_for(channel.stop(), 5)


async def test_stop_unregisters_the_receiver_provider(
    channel: FcmPushChannel, fake_receiver: FakeReceiver
) -> None:
    state = fork_module("NovaApi.ExecuteAction.LocateTracker.location_request")._fcm_receiver_state
    await channel.start()
    assert state["getter"] is not None
    await channel.stop()
    assert state["getter"] is None


async def test_start_cancelled_by_its_timeout_leaves_nothing_running(
    channel: FcmPushChannel, fake_receiver: FakeReceiver, fork: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = asyncio.Event()

    async def slow_setup(cache: object) -> FakeReceiver:
        await release.wait()
        return fake_receiver

    monkeypatch.setattr(fork, "_setup_fcm_receiver", slow_setup)
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.05):
            await channel.start()
    assert not channel.snapshot().healthy
    release.set()  # the fork's setup finishes after the start was given up
    await channel.stop()
    assert fake_receiver.stopped == 1


async def test_stopped_channel_has_no_proxy(
    channel: FcmPushChannel, fake_receiver: FakeReceiver
) -> None:
    await channel.start()
    await channel.stop()
    with pytest.raises(PushNotStartedError):
        _ = channel.proxy


async def test_stop_while_the_setup_hangs_does_not_cancel_it(
    channel: FcmPushChannel, fake_receiver: FakeReceiver, fork: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = asyncio.Event()
    cancelled: list[None] = []

    async def slow_setup(cache: object) -> FakeReceiver:
        try:
            await release.wait()
        except asyncio.CancelledError:
            cancelled.append(None)
            raise
        return fake_receiver

    monkeypatch.setattr(fork, "_setup_fcm_receiver", slow_setup)
    monkeypatch.setattr(fcm, "RECEIVER_STOP_TIMEOUT_S", 0.05)
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.02):
            await channel.start()
    await asyncio.wait_for(channel.stop(), 5)  # gives up waiting, does not hang
    assert not cancelled
    release.set()  # the setup finishes later; its receiver is stopped in the background
    await asyncio.sleep(0.1)
    assert fake_receiver.stopped == 1
