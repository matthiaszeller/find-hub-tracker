"""``findhub-auth``: the fork's standalone Google login, run on the host without its menu.

Mirrors the fork's ``_run_cli`` and ``_run_cli_bootstrap`` minus the tracker menu and the
SIGTERM machinery, and writes a complete ``secrets.json``. Needs the ``auth`` extra
(selenium, undetected-chromedriver) and a local Chrome; the gateway container never runs it.
"""

import argparse
import asyncio
import contextlib
import logging
import os
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Final

import aiohttp
from findhub_contract import AuthState

from findhub_gateway.google.bootstrap import fork_module, load_fork
from findhub_gateway.google.mapping import device_from_row
from findhub_gateway.google.session import read_auth_state

_LOGGER = logging.getLogger(__name__)
EXIT_OK: Final = 0
EXIT_MISSING_EXTRA: Final = 1
EXIT_INCOMPLETE: Final = 2
_CONNECTION_LIMIT: Final = 16
_INSTALL_HINT: Final = "install with `uv sync --package findhub-gateway --extra auth`"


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


def _type_name(pb2: Any, value: object) -> str | None:
    if not isinstance(value, int) or isinstance(value, bool):
        return None
    try:
        return str(pb2.SpotDeviceType.Name(value))
    except ValueError:
        return None


async def _list_devices(session: aiohttp.ClientSession, cache: Any) -> list[str]:
    """Names of the account's devices, mapped by the gateway's own row mapping."""
    nbe = fork_module("NovaApi.ListDevices.nbe_list_devices")
    decoder = fork_module("ProtoDecoders.decoder")
    pb2 = fork_module("ProtoDecoders.DeviceUpdate_pb2")
    hex_payload = await nbe.async_request_device_list(session=session, cache=cache, namespace="")
    rows = decoder.get_devices_with_location(decoder.parse_device_list_protobuf(hex_payload))
    names: list[str] = []
    for row in rows:
        device = device_from_row(row, _type_name(pb2, row.get("device_type")))
        if device is not None:
            names.append(device.name)
    return names


async def _bootstrap(fork: Any, cache: Any) -> None:
    """Sign-in 2 of 2: AAS token, vault keys and push credentials, then list the devices."""
    async with aiohttp.ClientSession(
        connector=aiohttp.TCPConnector(limit=_CONNECTION_LIMIT)
    ) as session:
        await fork._ensure_aas_token(cache)
        fcm = None
        try:
            with fork._deferred_writes(cache):
                await fork._ensure_vault_keys(cache)
                await fork._clear_stale_adm_token(cache)
                fcm = await fork._setup_fcm_receiver(cache)
                await fork._await_push_credentials(cache)
            names = await _list_devices(session, cache)
            _write(f"{len(names)} device(s) found")
            for name in names:
                _write(f"  {name}")
        finally:
            if fcm is not None:
                with contextlib.suppress(Exception):
                    await fcm.async_stop()
            with contextlib.suppress(Exception):
                await cache.close()


def _sign_in(fork: Any, *, reauth: bool) -> Callable[[], None] | None:
    """Sign-in 1 of 2 (browser). Puts cleared tokens back if it ends without a fresh login."""
    restore: Callable[[], None] | None = None
    try:
        if reauth:
            restore = fork._clear_stale_tokens_for_reauth()
        fork._ensure_authenticated()
    except BaseException:
        if restore is not None:
            restore()
        raise
    return restore


def run(argv: Sequence[str] | None = None) -> int:
    """Run the CLI; returns the process exit code."""
    args = _build_parser().parse_args(argv)
    out: Path = args.out
    if args.check:
        state = read_auth_state(out)
        _write(state.value)
        return _exit_code(state)

    fork = load_fork(out)
    os.environ[fork_module("KeyBackup.shared_key_retrieval")._ENV_CLI_PROCESS] = "1"
    fork._configure_cli_logging(debug_flag=args.debug, env=os.environ)
    fork._RUN_OPTIONS.set(
        fork._RunOptions(reauth=args.reauth, account_check=not args.no_account_check)
    )
    try:
        _sign_in(fork, reauth=args.reauth)
        cache = fork._register_file_cache("")
        asyncio.run(_bootstrap(fork, cache))
    except ImportError as exc:
        _write(f"browser login needs extra packages ({exc}); {_INSTALL_HINT}")
        return EXIT_MISSING_EXTRA
    state = read_auth_state(out)
    _write(f"credentials: {state.value}")
    return _exit_code(state)


def main() -> None:
    """Console-script entry point; the fork's ``SystemExit`` codes pass through."""
    sys.exit(run())
