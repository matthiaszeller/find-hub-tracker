import importlib.util
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "sync_fork.py"


def test_vendor_matches_upstream_hashes() -> None:
    spec = importlib.util.spec_from_file_location("sync_fork_integrity", SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    assert mod.verify() == []
