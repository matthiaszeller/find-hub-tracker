import importlib.util
import subprocess
import sys
import textwrap
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "sync_fork.py"
SRC = "custom_components/googlefindmy"


@pytest.fixture(scope="module")
def sf() -> ModuleType:
    spec = importlib.util.spec_from_file_location("sync_fork_under_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


BASE_FILES = {
    "LICENSE": "license text\n",
    f"{SRC}/__init__.py": "raise RuntimeError('HA setup, never copied')\n",
    f"{SRC}/api.py": "x = 1\n",
    f"{SRC}/coordinator/__init__.py": "",
    f"{SRC}/const.py": "DOMAIN = 'x'\n",
    f"{SRC}/exceptions.py": "class E(Exception): ...\n",
    f"{SRC}/main.py": textwrap.dedent(
        """
        try:
            from custom_components.googlefindmy import api
        except ImportError:
            api = None
        from custom_components.googlefindmy import get_proto_decoder
        from .const import DOMAIN
        """
    ),
    f"{SRC}/Auth/__init__.py": "",
    f"{SRC}/Auth/token_cache.py": textwrap.dedent(
        """
        from typing import TYPE_CHECKING
        import json
        from aiohttp import ClientSession
        from ..exceptions import E
        from . import helper
        if TYPE_CHECKING:
            from custom_components.googlefindmy.not_copied import Thing
            import not_allowed_pkg
        """
    ),
    f"{SRC}/Auth/helper.py": "",
    f"{SRC}/Auth/fcm_receiver.py": "x = 1\n",
    f"{SRC}/Auth/notes.txt": "not python\n",
    f"{SRC}/NovaApi/__init__.py": "",
    f"{SRC}/NovaApi/ExecuteAction/__init__.py": "",
    f"{SRC}/NovaApi/ExecuteAction/PlaySound/__init__.py": "",
    f"{SRC}/NovaApi/ExecuteAction/PlaySound/sound.py": "x = 1\n",
    f"{SRC}/SpotApi/CreateBleDevice/__init__.py": "",
    f"{SRC}/SpotApi/CreateBleDevice/create_ble_device.py": "x = 1\n",
    f"{SRC}/SpotApi/CreateBleDevice/config.py": "x = 1\n",
    f"{SRC}/SpotApi/UploadPrecomputedPublicKeyIds/__init__.py": "",
    f"{SRC}/SpotApi/UploadPrecomputedPublicKeyIds/upload_precomputed_public_key_ids.py": "",
}


def make_fork(root: Path, overrides: dict[str, str] | None = None) -> Path:
    files = {**BASE_FILES, **(overrides or {})}
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def run(*args: str) -> None:
        subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)

    run("init", "-q")
    run("-c", "user.name=t", "-c", "user.email=t@t", "add", "-A")
    run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "fork")
    run("tag", "1.0.0")
    return root


def do_sync(sf: ModuleType, fork: Path, dest: Path) -> list[str]:
    return sf.sync(fork, "1.0.0", "https://example.invalid/fork.git", dest, import_check=False)


def test_copy_rules(sf: ModuleType, tmp_path: Path) -> None:
    dest = tmp_path / "gfmy"
    assert do_sync(sf, make_fork(tmp_path / "fork"), dest) == []
    copied = set(sf.vendored_files(dest))
    assert copied == {
        "LICENSE",
        "const.py",
        "exceptions.py",
        "main.py",
        "Auth/__init__.py",
        "Auth/helper.py",
        "Auth/token_cache.py",
        "NovaApi/__init__.py",
        "NovaApi/ExecuteAction/__init__.py",
        "SpotApi/CreateBleDevice/__init__.py",
        "SpotApi/CreateBleDevice/config.py",
    }
    assert not (dest / "__init__.py").exists()
    assert (dest / "const.py").read_bytes() == BASE_FILES[f"{SRC}/const.py"].encode()
    text = (dest / "UPSTREAM.md").read_text()
    assert "Tag: `1.0.0`" in text
    assert sf.verify(dest) == []


def test_verify_detects_edits(sf: ModuleType, tmp_path: Path) -> None:
    dest = tmp_path / "gfmy"
    assert do_sync(sf, make_fork(tmp_path / "fork"), dest) == []
    (dest / "const.py").write_text("DOMAIN = 'edited'\n")
    (dest / "extra.py").write_text("")
    (dest / "Auth" / "helper.py").unlink()
    problems = sf.verify(dest)
    assert "modified: const.py" in problems
    assert "extra file not in UPSTREAM.md: extra.py" in problems
    assert "missing file: Auth/helper.py" in problems


def test_unknown_internal_import_fails(sf: ModuleType, tmp_path: Path) -> None:
    fork = make_fork(
        tmp_path / "fork",
        {f"{SRC}/Auth/helper.py": "from custom_components.googlefindmy.api_client import x\n"},
    )
    dest = tmp_path / "gfmy"
    errors = do_sync(sf, fork, dest)
    assert any("Auth/helper.py:1" in e and "api_client" in e for e in errors)
    assert not dest.exists()


def test_unknown_relative_import_fails(sf: ModuleType, tmp_path: Path) -> None:
    fork = make_fork(tmp_path / "fork", {f"{SRC}/Auth/helper.py": "from .missing import x\n"})
    errors = do_sync(sf, fork, tmp_path / "gfmy")
    assert any("Auth.missing" in e for e in errors)


def test_import_module_string_checked(sf: ModuleType, tmp_path: Path) -> None:
    code = (
        "from importlib import import_module\n"
        "import_module('custom_components.googlefindmy.nope')\n"
    )
    fork = make_fork(tmp_path / "fork", {f"{SRC}/Auth/helper.py": code})
    errors = do_sync(sf, fork, tmp_path / "gfmy")
    assert any("'nope'" in e for e in errors)


def test_unknown_external_fails(sf: ModuleType, tmp_path: Path) -> None:
    fork = make_fork(tmp_path / "fork", {f"{SRC}/Auth/helper.py": "import requests\n"})
    errors = do_sync(sf, fork, tmp_path / "gfmy")
    assert any("Auth/helper.py:1" in e and "requests" in e for e in errors)


def test_type_checking_imports_ignored(sf: ModuleType, tmp_path: Path) -> None:
    # BASE token_cache.py already has unresolvable imports under TYPE_CHECKING.
    assert do_sync(sf, make_fork(tmp_path / "fork"), tmp_path / "gfmy") == []


def test_allowed_missing_passes(sf: ModuleType, tmp_path: Path) -> None:
    code = (
        "from custom_components.googlefindmy.SpotApi.CreateBleDevice.create_ble_device "
        "import create\n"
    )
    fork = make_fork(tmp_path / "fork", {f"{SRC}/Auth/helper.py": code})
    assert do_sync(sf, fork, tmp_path / "gfmy") == []


def test_syntax_error_fails(sf: ModuleType, tmp_path: Path) -> None:
    fork = make_fork(tmp_path / "fork", {f"{SRC}/Auth/helper.py": "def broken(:\n"})
    errors = do_sync(sf, fork, tmp_path / "gfmy")
    assert any("Auth/helper.py" in e and "does not compile" in e for e in errors)
