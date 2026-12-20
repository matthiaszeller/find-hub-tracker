"""The host login's fork steps: browser sign-in, then keys, push registration, device list.

``findhub-auth`` drives these in order. They mirror the fork's own CLI, which is why they call
its private functions; this module is the one place that does. Each await is bounded by a named
timeout and fails as a ``ProblemError``. Two steps wait for the person and have none: the
browser sign-in (``sign_in``) and the vault keys (the fork can open the browser again for them).
A blocking call the fork runs in a thread, such as the gpsoauth exchange in the AAS token step,
cannot be cancelled and can still delay the process exit after its timeout fired.
"""

import asyncio
import contextlib
import os
from collections.abc import Awaitable, Callable
from pathlib import Path
from types import ModuleType
from typing import Any, Final

from findhub_contract import Device, ProblemCode

from findhub_gateway.errors import ProblemError
from findhub_gateway.google.backend import fetch_devices
from findhub_gateway.google.bootstrap import fork_module, load_fork
from findhub_gateway.google.fcm import RECEIVER_STOP_TIMEOUT_S
from findhub_gateway.google.session import new_http_session

# Network exchanges the fork runs for one account: AAS token.
TOKEN_TIMEOUT_S: Final = 60.0
PUSH_RECEIVER_TIMEOUT_S: Final = 60.0
# Local file work.
CACHE_TIMEOUT_S: Final = 10.0
# The fork's own wait for the push registration is 60 s plus a 2 s grace.
PUSH_REGISTRATION_TIMEOUT_S: Final = 90.0
DEVICE_LIST_TIMEOUT_S: Final = 60.0


async def _bounded[T](
    step: str,
    timeout_s: float,
    call: Awaitable[T],
    *,
    code: ProblemCode = ProblemCode.UPSTREAM_ERROR,
) -> T:
    """Await ``call`` for at most ``timeout_s``; only our own deadline becomes a problem."""
    try:
        async with asyncio.timeout(timeout_s) as deadline:
            return await call
    except TimeoutError as exc:
        # aiohttp's ServerTimeoutError is a TimeoutError too: that one is the fork's own.
        if not deadline.expired():
            raise
        raise ProblemError(code, f"login step '{step}' timed out after {timeout_s:.0f} s") from exc


async def _stop(fcm: Any, cache: Any) -> None:
    """Stop the push receiver and close the cache; neither may hang or fail the login."""
    if fcm is not None:
        with contextlib.suppress(Exception):
            async with asyncio.timeout(RECEIVER_STOP_TIMEOUT_S):
                await fcm.async_stop()
    with contextlib.suppress(Exception):
        async with asyncio.timeout(CACHE_TIMEOUT_S):
            await cache.close()


def prepare_fork(
    secrets_path: Path, *, reauth: bool, debug: bool, account_check: bool
) -> ModuleType:
    """Load the fork for the CLI run: process flag, logging and run options."""
    fork = load_fork(secrets_path)
    os.environ[fork_module("KeyBackup.shared_key_retrieval")._ENV_CLI_PROCESS] = "1"
    fork._configure_cli_logging(debug_flag=debug, env=os.environ)
    fork._RUN_OPTIONS.set(fork._RunOptions(reauth=reauth, account_check=account_check))
    return fork


def sign_in(fork: ModuleType, *, reauth: bool) -> None:
    """Browser sign-in. A failed ``--reauth`` puts the cleared tokens back before it raises."""
    restore: Callable[[], None] | None = None
    try:
        if reauth:
            restore = fork._clear_stale_tokens_for_reauth()
        fork._ensure_authenticated()
    except BaseException:
        if restore is not None:
            restore()
        raise


async def finish_login(fork: ModuleType) -> list[Device]:
    """AAS token, vault keys and push credentials; returns the account's devices."""
    cache = fork._register_file_cache("")
    fcm = None
    try:
        async with new_http_session() as http:
            await _bounded("aas token", TOKEN_TIMEOUT_S, fork._ensure_aas_token(cache))
            with fork._deferred_writes(cache):
                # Unbounded: may reopen the browser and wait for the person.
                await fork._ensure_vault_keys(cache)
                await _bounded("adm token", CACHE_TIMEOUT_S, fork._clear_stale_adm_token(cache))
                # asyncio.timeout cancels the setup in place. Nothing is left half-built: its
                # only await is ``async_initialize``, and the receiver's tasks start after it.
                fcm = await _bounded(
                    "push receiver",
                    PUSH_RECEIVER_TIMEOUT_S,
                    fork._setup_fcm_receiver(cache),
                    code=ProblemCode.PUSH_UNAVAILABLE,
                )
                await _bounded(
                    "push registration",
                    PUSH_REGISTRATION_TIMEOUT_S,
                    fork._await_push_credentials(cache),
                    code=ProblemCode.PUSH_UNAVAILABLE,
                )
            return await _bounded("device list", DEVICE_LIST_TIMEOUT_S, fetch_devices(http, cache))
    finally:
        await _stop(fcm, cache)
