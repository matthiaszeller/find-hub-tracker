import contextlib
import json
import os
from collections.abc import Awaitable, Callable, Iterator
from contextvars import ContextVar
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from findhub_gateway.app import auth_cli
from findhub_gateway.google import backend, login

ENV = "GOOGLEFINDMY_CLI_PROCESS"


class FakeFcm:
    def __init__(self, calls: list[str]) -> None:
        self._calls = calls

    async def async_stop(self) -> None:
        self._calls.append("fcm.stop")


class FakeCache:
    def __init__(self, calls: list[str]) -> None:
        self._calls = calls

    async def close(self) -> None:
        self._calls.append("cache.close")


class Harness:
    """A fake fork whose steps record into ``calls``; the ``*_error`` fields make steps fail."""

    def __init__(self, out: Path) -> None:
        self.out = out
        self.calls: list[str] = []
        self.env_at_login: str | None = None
        self.login_error: BaseException | None = None
        self.clear_result: Any = "restore"
        self.vault_error: BaseException | None = None
        self.options: ContextVar[Any] = ContextVar("opts", default=None)
        self.load_args: list[Any] = []
        self.fork = SimpleNamespace(
            _RUN_OPTIONS=self.options,
            _RunOptions=lambda **kw: SimpleNamespace(**kw),
            _ensure_authenticated=self._ensure_authenticated,
            _clear_stale_tokens_for_reauth=self._clear,
            _register_file_cache=self._register,
            _ensure_aas_token=self._step("aas"),
            _deferred_writes=self._deferred,
            _ensure_vault_keys=self._vault,
            _clear_stale_adm_token=self._step("adm"),
            _setup_fcm_receiver=self._setup,
            _await_push_credentials=self._step("await_push"),
            _configure_cli_logging=self._logging,
        )
        self._modules = {
            "KeyBackup.shared_key_retrieval": SimpleNamespace(_ENV_CLI_PROCESS=ENV),
            "NovaApi.ListDevices.nbe_list_devices": SimpleNamespace(
                async_request_device_list=self._request
            ),
            "ProtoDecoders.decoder": SimpleNamespace(
                parse_device_list_protobuf=lambda h: h,
                get_devices_with_location=lambda d: [
                    {"id": "d1", "name": "Pixel"},
                    {"id": "d2", "name": "Tag", "device_type": 1},
                    {"name": "no id"},
                ],
            ),
            "ProtoDecoders.DeviceUpdate_pb2": SimpleNamespace(
                SpotDeviceType=SimpleNamespace(Name=lambda v: "DEVICE_TYPE_TAG")
            ),
        }

    def load(self, path: Path) -> Any:
        self.calls.append("load_fork")
        self.load_args.append(path)
        return self.fork

    def fork_module(self, name: str) -> Any:
        return self._modules[name]

    def _ensure_authenticated(self) -> bool:
        self.calls.append("ensure_authenticated")
        self.env_at_login = os.environ.get(ENV)
        if self.login_error is not None:
            raise self.login_error
        self.out.write_text(json.dumps({"aas_token": "a", "shared_key": "k"}))
        return True

    def _clear(self) -> Any:
        self.calls.append("clear")
        if self.clear_result == "restore":
            return lambda: self.calls.append("restore")
        return None

    @contextlib.contextmanager
    def _deferred(self, cache: Any) -> Iterator[None]:
        self.calls.append("deferred.enter")
        yield
        self.calls.append("deferred.exit")

    def _step(self, name: str) -> Callable[[Any], Awaitable[None]]:
        async def step(cache: Any) -> None:
            self.calls.append(name)

        return step

    async def _vault(self, cache: Any) -> bool:
        self.calls.append("vault")
        if self.vault_error is not None:
            raise self.vault_error
        return True

    async def _setup(self, cache: Any) -> FakeFcm:
        self.calls.append("setup_fcm")
        return FakeFcm(self.calls)

    def _register(self, entry: str) -> FakeCache:
        self.calls.append(f"register({entry!r})")
        return FakeCache(self.calls)

    def _logging(self, *, debug_flag: bool, env: Any) -> None:
        self.calls.append(f"logging({debug_flag})")

    async def _request(self, **kw: Any) -> str:
        self.calls.append("request_device_list")
        return "00"


@pytest.fixture
def h(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Harness:
    harness = Harness(tmp_path / "secrets.json")
    monkeypatch.setattr(login, "load_fork", harness.load)
    monkeypatch.setattr(login, "fork_module", harness.fork_module)
    monkeypatch.setattr(backend, "fork_module", harness.fork_module)
    monkeypatch.setattr(auth_cli, "_missing_browser_extra", lambda: None)
    monkeypatch.delenv(ENV, raising=False)
    return harness


def test_happy_path_order_and_env(h: Harness, capsys: pytest.CaptureFixture[str]) -> None:
    code = auth_cli.run(["--out", str(h.out)])
    assert code == 0
    assert h.load_args == [h.out]
    assert h.env_at_login == "1"
    assert h.calls == [
        "load_fork",
        "logging(False)",
        "ensure_authenticated",
        "register('')",
        "aas",
        "deferred.enter",
        "vault",
        "adm",
        "setup_fcm",
        "await_push",
        "deferred.exit",
        "request_device_list",
        "fcm.stop",
        "cache.close",
    ]
    assert h.options.get().reauth is False
    assert h.options.get().account_check is True
    out = capsys.readouterr().out
    assert "2 device(s) found" in out
    assert "Pixel" in out
    assert "Tag" in out


def test_options_and_debug(h: Harness) -> None:
    auth_cli.run(["--out", str(h.out), "--reauth", "--debug", "--no-account-check"])
    assert h.options.get().reauth is True
    assert h.options.get().account_check is False
    assert h.calls[:4] == ["load_fork", "logging(True)", "clear", "ensure_authenticated"]
    assert "restore" not in h.calls


@pytest.mark.parametrize("error", [SystemExit(3), KeyboardInterrupt(), RuntimeError("x")])
def test_reauth_failure_restores_and_reraises(h: Harness, error: BaseException) -> None:
    h.login_error = error
    with pytest.raises(type(error)):
        auth_cli.run(["--out", str(h.out), "--reauth"])
    assert h.calls[-1] == "restore"
    assert "register('')" not in h.calls


def test_reauth_with_nothing_to_clear(h: Harness) -> None:
    h.clear_result = None
    h.login_error = SystemExit(1)
    with pytest.raises(SystemExit):
        auth_cli.run(["--out", str(h.out), "--reauth"])
    assert "restore" not in h.calls


def test_no_restore_without_reauth(h: Harness) -> None:
    h.login_error = SystemExit(3)
    with pytest.raises(SystemExit) as info:
        auth_cli.run(["--out", str(h.out)])
    assert info.value.code == 3
    assert "restore" not in h.calls


def test_vault_failure_still_stops_fcm_and_passes_exit_code(h: Harness) -> None:
    h.vault_error = SystemExit(1)
    with pytest.raises(SystemExit):
        auth_cli.run(["--out", str(h.out)])
    assert "request_device_list" not in h.calls
    assert h.calls[-1] == "cache.close"


def test_selenium_missing(h: Harness, capsys: pytest.CaptureFixture[str]) -> None:
    h.login_error = ModuleNotFoundError("No module named 'selenium'")
    assert auth_cli.run(["--out", str(h.out)]) == 1
    assert "--extra auth" in capsys.readouterr().out


def test_incomplete_file_exits_2(h: Harness, capsys: pytest.CaptureFixture[str]) -> None:
    def partial() -> bool:
        h.out.write_text(json.dumps({"aas_token": "a"}))
        return True

    h.fork._ensure_authenticated = partial
    assert auth_cli.run(["--out", str(h.out)]) == 2
    assert "incomplete" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("content", "code", "word"),
    [
        (None, 2, "missing"),
        ({"aas_token": "a"}, 2, "incomplete"),
        ({"aas_token": "a", "shared_key": "k"}, 0, "ok"),
    ],
)
def test_check(
    h: Harness,
    capsys: pytest.CaptureFixture[str],
    content: dict[str, str] | None,
    code: int,
    word: str,
) -> None:
    if content is not None:
        h.out.write_text(json.dumps(content))
    assert auth_cli.run(["--out", str(h.out), "--check"]) == code
    assert capsys.readouterr().out.strip() == word
    assert h.calls == []
    assert ENV not in os.environ


def test_preflight_blocks_before_fork(
    h: Harness, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.undo()
    real = auth_cli.importlib.import_module

    def fake_import(name: str) -> Any:
        if name == "undetected_chromedriver":
            raise ModuleNotFoundError("No module named 'distutils'")
        return real(name)

    monkeypatch.setattr(login, "load_fork", lambda out: pytest.fail("fork loaded"))
    monkeypatch.setattr(auth_cli.importlib, "import_module", fake_import)
    monkeypatch.setattr(auth_cli, "_BROWSER_MODULES", ("undetected_chromedriver",))
    assert auth_cli.run(["--out", str(h.out)]) == 1
    out = capsys.readouterr().out
    assert "distutils" in out
    assert "--extra auth" in out
    assert h.calls == []
