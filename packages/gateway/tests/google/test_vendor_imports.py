import sys
import warnings
from importlib import import_module
from pathlib import Path
from types import ModuleType

from findhub_gateway.google.bootstrap import (
    FORK_PACKAGE,
    VENDOR_DIR,
    fork_module,
    load_fork,
)

ENTRY_MODULES = (
    "NovaApi.ListDevices.nbe_list_devices",
    "NovaApi.ExecuteAction.LocateTracker.location_request",
    "NovaApi.ExecuteAction.LocateTracker.decrypt_locations",
    "Auth.fcm_receiver_ha",
    "Auth.token_cache",
    "SpotApi.GetEidInfoForE2eeDevices.get_owner_key",
    "ProtoDecoders.decoder",
    "exceptions",
)


class VendorDeprecationReport(UserWarning):
    """A DeprecationWarning raised by vendored code: reported at re-pin, never failing."""


def test_runs_on_python_315() -> None:
    assert sys.version_info >= (3, 15)


def test_load_fork_is_idempotent_and_sets_env(fork: ModuleType, tmp_path: Path) -> None:
    import os

    again = load_fork(tmp_path / "other.json")
    assert again is fork
    assert os.environ["GOOGLEFINDMY_SECRETS_PATH"] == str(tmp_path / "other.json")
    assert sys.modules[FORK_PACKAGE].__path__ == [str(VENDOR_DIR)]  # type: ignore[attr-defined]


def test_closure_imports_cleanly(fork: ModuleType) -> None:
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        for name in ENTRY_MODULES:
            import_module(f"{FORK_PACKAGE}.{name}")
    assert "selenium" not in sys.modules
    assert fork_module("exceptions") is sys.modules[f"{FORK_PACKAGE}.exceptions"]

    foreign: list[str] = []
    for w in caught:
        if not issubclass(w.category, DeprecationWarning):
            continue
        where = f"{w.filename}:{w.lineno}: {w.message}"
        if "_vendor" in Path(w.filename).parts:
            warnings.warn(f"{w.category.__name__} {where}", VendorDeprecationReport, stacklevel=1)
        else:
            foreign.append(f"{w.category.__name__} {where}")
    assert not foreign, "DeprecationWarning from outside _vendor/:\n" + "\n".join(foreign)
