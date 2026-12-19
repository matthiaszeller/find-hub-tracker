"""The only place that touches ``sys.modules`` / env for the vendored fork.

The fork's standalone CLI (``main.py``) registers a virtual package
``custom_components.googlefindmy`` and stubs ``homeassistant.*`` when it is imported from a
directory not named ``custom_components/googlefindmy``. We load ``main.py`` the same way.
"""

import importlib
import importlib.util
import logging
import os
import sys
from pathlib import Path
from types import ModuleType
from typing import Final

VENDOR_DIR: Final = Path(__file__).resolve().parents[1] / "_vendor" / "gfmy"
FORK_PACKAGE: Final = "custom_components.googlefindmy"
MAIN_NAME: Final = f"{FORK_PACKAGE}.main"
FORK_LOG_LEVEL: Final = "WARNING"  # overridden by gateway settings (fork_log_level)


def load_fork(secrets_path: Path, log_level: str | int = FORK_LOG_LEVEL) -> ModuleType:
    """Load the fork's ``main.py`` as ``custom_components.googlefindmy.main`` (idempotent)."""
    os.environ["GOOGLEFINDMY_SECRETS_PATH"] = str(secrets_path)
    logging.getLogger(FORK_PACKAGE).setLevel(log_level)
    existing = sys.modules.get(MAIN_NAME)
    if existing is not None:
        return existing

    # Checked before main.py runs: its shim then installs a stub finder that answers find_spec.
    if importlib.util.find_spec("homeassistant") is not None:
        raise RuntimeError("a real homeassistant is importable; the fork must see only its stub")
    spec = importlib.util.spec_from_file_location(MAIN_NAME, VENDOR_DIR / "main.py")
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load fork main.py from {VENDOR_DIR}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[MAIN_NAME] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(MAIN_NAME, None)
        raise

    package = sys.modules.get(FORK_PACKAGE)
    if package is None or list(getattr(package, "__path__", [])) != [str(VENDOR_DIR)]:
        raise RuntimeError(
            f"virtual package {FORK_PACKAGE} has unexpected __path__: "
            f"{getattr(package, '__path__', None)!r}"
        )
    return module


def fork_module(dotted: str) -> ModuleType:
    """Import ``custom_components.googlefindmy.<dotted>`` (call after ``load_fork``)."""
    return importlib.import_module(f"{FORK_PACKAGE}.{dotted}")
