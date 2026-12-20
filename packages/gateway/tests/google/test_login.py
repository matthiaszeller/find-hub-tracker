"""``google.login`` with a fake fork: step order, cleanup and the timeout of every step."""

import asyncio
import contextlib
import os
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from findhub_contract import Device, ProblemCode

from findhub_gateway.errors import ProblemError
from findhub_gateway.google import login
from findhub_gateway.google.error_map import Mapped

DEVICE = Device(id="d1", name="Pixel", type="phone")


class FakeFork:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.hang: str | None = None
        self.cache = SimpleNamespace(close=self._step("cache.close"))
        self.fcm = SimpleNamespace(async_stop=self._step("fcm.stop"))

    def _step(self, name: str) -> Any:
        async def step(*args: Any) -> Any:
            self.calls.append(name)
            if self.hang == name:
                await asyncio.sleep(3600)
            return self.fcm if name == "setup_fcm" else True

        return step

    def __getattr__(self, name: str) -> Any:
        steps = {
            "_ensure_aas_token": "aas",
            "_ensure_vault_keys": "vault",
            "_clear_stale_adm_token": "adm",
            "_setup_fcm_receiver": "setup_fcm",
            "_await_push_credentials": "await_push",
        }
        if name not in steps:
            raise AttributeError(name)
        return self._step(steps[name])

    def _register_file_cache(self, entry: str) -> Any:
        self.calls.append("register")
        return self.cache

    @contextlib.contextmanager
    def _deferred_writes(self, cache: Any):  # type: ignore[no-untyped-def]
        self.calls.append("deferred.enter")
        yield
        self.calls.append("deferred.exit")


def _unmapped(exc: BaseException) -> Mapped:
    """Stand-in for the fork-aware mapping: what an exception it does not know becomes."""
    return Mapped(ProblemError(ProblemCode.INTERNAL_ERROR))


@pytest.fixture
def fake_fork(monkeypatch: pytest.MonkeyPatch) -> FakeFork:
    fake = FakeFork()

    async def fetch(http: Any, cache: Any) -> list[Device]:
        fake.calls.append("devices")
        if fake.hang == "devices":
            await asyncio.sleep(3600)
        return [DEVICE]

    monkeypatch.setattr(login, "fetch_devices", fetch)
    for name in (
        "TOKEN_TIMEOUT_S",
        "PUSH_RECEIVER_TIMEOUT_S",
        "CACHE_TIMEOUT_S",
        "PUSH_REGISTRATION_TIMEOUT_S",
        "DEVICE_LIST_TIMEOUT_S",
        "RECEIVER_STOP_TIMEOUT_S",
    ):
        monkeypatch.setattr(login, name, 0.01)
    return fake


async def test_bootstrap_order_and_cleanup(fake_fork: FakeFork) -> None:
    assert await login.finish_login(fake_fork) == [DEVICE]  # type: ignore[arg-type]
    assert fake_fork.calls == [
        "register",
        "aas",
        "deferred.enter",
        "vault",
        "adm",
        "setup_fcm",
        "await_push",
        "deferred.exit",
        "devices",
        "fcm.stop",
        "cache.close",
    ]


@pytest.mark.parametrize(
    ("step", "label", "code"),
    [
        ("aas", "aas token", ProblemCode.UPSTREAM_ERROR),
        ("adm", "adm token", ProblemCode.UPSTREAM_ERROR),
        ("setup_fcm", "push receiver", ProblemCode.PUSH_UNAVAILABLE),
        ("await_push", "push registration", ProblemCode.PUSH_UNAVAILABLE),
        ("devices", "device list", ProblemCode.UPSTREAM_ERROR),
    ],
)
async def test_each_step_times_out_as_problem(
    fake_fork: FakeFork, step: str, label: str, code: ProblemCode
) -> None:
    fake_fork.hang = step
    with pytest.raises(ProblemError) as info:
        await login.finish_login(fake_fork)  # type: ignore[arg-type]
    assert info.value.code is code
    assert label in str(info.value)
    assert fake_fork.calls[-1] == "cache.close"


async def test_receiver_setup_timeout_cancels_the_setup(fake_fork: FakeFork) -> None:
    async def setup(cache: Any) -> Any:
        fake_fork.calls.append("setup_fcm")
        try:
            await asyncio.sleep(3600)
        finally:
            fake_fork.calls.append("setup_fcm.cancelled")

    fake_fork._setup_fcm_receiver = setup  # type: ignore[method-assign]
    with pytest.raises(ProblemError) as info:
        await login.finish_login(fake_fork)  # type: ignore[arg-type]
    assert info.value.code is ProblemCode.PUSH_UNAVAILABLE
    assert fake_fork.calls.index("setup_fcm.cancelled") < fake_fork.calls.index("cache.close")


async def test_hanging_cleanup_does_not_hang(fake_fork: FakeFork) -> None:
    fake_fork.hang = "fcm.stop"
    assert await login.finish_login(fake_fork) == [DEVICE]  # type: ignore[arg-type]
    assert fake_fork.calls[-1] == "cache.close"


async def test_sign_in_restores_tokens_when_login_fails() -> None:
    calls: list[str] = []

    def fail() -> None:
        raise SystemExit(3)

    fork = SimpleNamespace(
        _clear_stale_tokens_for_reauth=lambda: lambda: calls.append("restore"),
        _ensure_authenticated=fail,
    )
    with pytest.raises(SystemExit):
        await login.sign_in(fork, reauth=True)  # type: ignore[arg-type]
    assert calls == ["restore"]


async def test_sign_in_without_reauth_clears_nothing() -> None:
    fork = SimpleNamespace(
        _clear_stale_tokens_for_reauth=lambda: pytest.fail("cleared"),
        _ensure_authenticated=lambda: True,
    )
    await login.sign_in(fork, reauth=False)  # type: ignore[arg-type]


def test_prepare_fork_sets_flag_and_options(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: dict[str, Any] = {}
    options: list[Any] = []
    fork = SimpleNamespace(
        _configure_cli_logging=lambda *, debug_flag, env: seen.update(debug=debug_flag),
        _RUN_OPTIONS=SimpleNamespace(set=options.append),
        _RunOptions=lambda **kw: SimpleNamespace(**kw),
    )
    monkeypatch.setattr(login, "load_fork", lambda path: fork)
    monkeypatch.setattr(
        login, "fork_module", lambda name: SimpleNamespace(_ENV_CLI_PROCESS="FHT_TEST_CLI")
    )
    monkeypatch.delenv("FHT_TEST_CLI", raising=False)
    assert login.prepare_fork(tmp_path, reauth=True, debug=True, account_check=False) is fork
    assert seen == {"debug": True}
    assert (options[0].reauth, options[0].account_check) == (True, False)
    assert os.environ.pop("FHT_TEST_CLI") == "1"


async def test_vault_keys_are_bounded_by_the_person_step_bound(
    fake_fork: FakeFork, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(login, "PERSON_STEP_TIMEOUT_S", 0.01)
    fake_fork.hang = "vault"
    with pytest.raises(ProblemError, match="vault keys") as info:
        await login.finish_login(fake_fork)  # type: ignore[arg-type]
    assert info.value.code is ProblemCode.UPSTREAM_ERROR
    assert fake_fork.calls[-1] == "cache.close"


async def test_sign_in_that_outlasts_the_bound_fails_and_restores(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    release = threading.Event()
    monkeypatch.setattr(login, "PERSON_STEP_TIMEOUT_S", 0.01)
    fork = SimpleNamespace(
        _clear_stale_tokens_for_reauth=lambda: lambda: calls.append("restore"),
        _ensure_authenticated=lambda: release.wait(10),
    )
    with pytest.raises(ProblemError, match="browser sign-in") as info:
        await login.sign_in(fork, reauth=True)  # type: ignore[arg-type]
    release.set()
    assert info.value.code is ProblemCode.UPSTREAM_ERROR
    assert calls == ["restore"]


async def test_cancelled_sign_in_restores_tokens() -> None:
    calls: list[str] = []
    release = threading.Event()
    fork = SimpleNamespace(
        _clear_stale_tokens_for_reauth=lambda: lambda: calls.append("restore"),
        _ensure_authenticated=lambda: release.wait(10),
    )
    task = asyncio.ensure_future(login.sign_in(fork, reauth=True))  # type: ignore[arg-type]
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    release.set()
    assert calls == ["restore"]


async def test_our_own_problem_passes_through_unchanged() -> None:
    problem = ProblemError(ProblemCode.PUSH_UNAVAILABLE)

    def fail() -> None:
        raise problem

    with pytest.raises(ProblemError) as info:
        await login.sign_in(SimpleNamespace(_ensure_authenticated=fail), reauth=False)  # type: ignore[arg-type]
    assert info.value is problem


async def test_sign_in_maps_a_fork_exception(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(login, "map_exception", _unmapped)

    def fail() -> None:
        raise ValueError("boom")

    with pytest.raises(ProblemError, match="ValueError: boom") as info:
        await login.sign_in(SimpleNamespace(_ensure_authenticated=fail), reauth=False)  # type: ignore[arg-type]
    assert info.value.code is ProblemCode.INTERNAL_ERROR


async def test_finish_login_maps_a_fork_exception(
    fake_fork: FakeFork, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(login, "map_exception", _unmapped)

    async def broken(*args: Any) -> None:
        raise ValueError("boom")

    fake_fork._ensure_aas_token = broken  # type: ignore[method-assign]
    with pytest.raises(ProblemError, match="ValueError: boom"):
        await login.finish_login(fake_fork)  # type: ignore[arg-type]
    assert fake_fork.calls[-1] == "cache.close"


async def test_fork_request_timeout_is_not_reported_as_ours(
    fake_fork: FakeFork, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fetch(http: Any, cache: Any) -> list[Device]:
        raise TimeoutError("request timed out")

    monkeypatch.setattr(login, "DEVICE_LIST_TIMEOUT_S", 60.0)
    monkeypatch.setattr(login, "fetch_devices", fetch)
    monkeypatch.setattr(login, "map_exception", _unmapped)
    with pytest.raises(ProblemError, match="request timed out") as info:
        await login.finish_login(fake_fork)  # type: ignore[arg-type]
    assert "timed out after" not in str(info.value)


async def test_keyboard_interrupt_still_cleans_up(fake_fork: FakeFork) -> None:
    async def interrupted(*args: Any) -> None:
        raise KeyboardInterrupt

    fake_fork._ensure_aas_token = interrupted  # type: ignore[method-assign]
    with pytest.raises(KeyboardInterrupt):
        await login.finish_login(fake_fork)  # type: ignore[arg-type]
    assert fake_fork.calls == ["register", "cache.close"]
