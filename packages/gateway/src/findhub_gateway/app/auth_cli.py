"""``findhub-auth``: the fork's standalone Google login, run on the host without its menu.

Mirrors the fork's own CLI login minus the tracker menu and the
SIGTERM machinery, and writes a complete ``secrets.json``. Needs the ``auth`` extra
(selenium, undetected-chromedriver) and a local Chrome; the gateway container never runs it.
"""

import argparse
import asyncio
import importlib
import logging
import sys
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType
from typing import Final

from findhub_contract import AuthState, Device

from findhub_gateway.errors import ProblemError
from findhub_gateway.google import finish_login, prepare_fork, read_auth_state, sign_in

_LOGGER = logging.getLogger(__name__)
EXIT_OK: Final = 0
EXIT_MISSING_EXTRA: Final = 1
EXIT_INCOMPLETE: Final = 2
EXIT_LOGIN_FAILED: Final = 4
_INSTALL_HINT: Final = (
    "run it with `uv run --package findhub-gateway --extra auth findhub-auth ...`"
    " (a plain `uv run` drops the extra)"
)


_BROWSER_MODULES: Final = ("selenium", "undetected_chromedriver")


def _missing_browser_extra() -> str | None:
    """Why the browser login cannot start (None if it can); before the fork's flow runs.

    The fork catches its own ImportError and only prints a pip hint, so check here first.
    """
    for name in _BROWSER_MODULES:
        try:
            importlib.import_module(name)
        except ImportError as exc:
            return f"{name}: {exc}"
    return None


def _write(text: str) -> None:
    sys.stdout.write(text + "\n")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="findhub-auth", description="Sign in to Google Find Hub and write secrets.json"
    )
    parser.add_argument("--out", type=Path, required=True, help="secrets.json to write")
    parser.add_argument("--reauth", action="store_true", help="clear cached tokens and sign in")
    parser.add_argument("--debug", action="store_true", help="log the fork's debug output")
    parser.add_argument(
        "--no-account-check",
        action="store_true",
        help="do not compare the signed-in account with the one in the file",
    )
    parser.add_argument(
        "--check", action="store_true", help="print the credential state; no browser"
    )
    return parser


def _exit_code(state: AuthState) -> int:
    return EXIT_OK if state is AuthState.OK else EXIT_INCOMPLETE


async def _login(fork: ModuleType, *, reauth: bool) -> list[Device]:
    await sign_in(fork, reauth=reauth)
    return await finish_login(fork)


def run(argv: Sequence[str] | None = None) -> int:
    """Run the CLI; returns the process exit code."""
    args = _build_parser().parse_args(argv)
    out: Path = args.out
    if args.check:
        state = read_auth_state(out)
        _write(state.value)
        return _exit_code(state)

    if (problem := _missing_browser_extra()) is not None:
        _write(f"browser login needs extra packages ({problem}); {_INSTALL_HINT}")
        return EXIT_MISSING_EXTRA
    try:
        fork = prepare_fork(
            out, reauth=args.reauth, debug=args.debug, account_check=not args.no_account_check
        )
        devices = asyncio.run(_login(fork, reauth=args.reauth))
    except ImportError as exc:
        _write(f"browser login needs extra packages ({exc}); {_INSTALL_HINT}")
        return EXIT_MISSING_EXTRA
    except ProblemError as exc:
        _write(f"login failed: {exc}")
        return EXIT_LOGIN_FAILED
    _write(f"{len(devices)} device(s) found")
    for device in devices:
        _write(f"  {device.name}")
    state = read_auth_state(out)
    _write(f"credentials: {state.value}")
    return _exit_code(state)


def main() -> None:
    """Console-script entry point; the fork's ``SystemExit`` codes pass through."""
    sys.exit(run())
