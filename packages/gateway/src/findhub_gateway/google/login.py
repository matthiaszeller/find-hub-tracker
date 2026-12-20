"""The host login's fork steps: browser sign-in, then keys, push registration, device list.

``findhub-auth`` drives these in order. They mirror the fork's own CLI, which is why they call
its private functions; this module is the one place that does. Each step is bounded by a named
timeout, and every exception the fork raises leaves as a ``ProblemError`` (through
``map_exception``). The two steps that wait for the person, the browser sign-in (``sign_in``)
and the vault keys (the fork can open the browser again for them), share one generous bound,
``PERSON_STEP_TIMEOUT_S``. A blocking call in a thread cannot be cancelled: the sign-in runs in
a daemon thread, so the process can exit after its timeout. After the vault bound the message can
come up to about 5 minutes late (``asyncio.run`` waits for the default executor), and the exit is
limited by the fork's own Selenium waits; there is no ``os._exit``, which would skip the ``atexit``
hook that closes Chrome. Ctrl-C or the timeout skips the fork's driver shutdown: Chrome is still
closed by its ``atexit`` hook, but its temp profile (after a timeout also chromedriver) may be
left behind. A fork exception that ``map_exception`` does not know is logged with its traceback.
"""

import asyncio
import contextlib
import contextvars
import os
import threading
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path
from types import ModuleType
from typing import Any, Final

from findhub_contract import Device, ProblemCode

from findhub_gateway.errors import ProblemError
from findhub_gateway.google.backend import fetch_devices
from findhub_gateway.google.bootstrap import fork_module, load_fork
from findhub_gateway.google.error_map import map_exception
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
# Steps that wait for the person in the browser (sign-in, vault keys): 15 minutes.
PERSON_STEP_TIMEOUT_S: Final = 900.0


@contextlib.contextmanager
def _fork_errors() -> Iterator[None]:
    """Turn what the fork raises into a ``ProblemError``.

    Not touched: ``SystemExit`` and ``KeyboardInterrupt`` (the fork's exit codes and the
    person's Ctrl-C), cancellation, and ``ImportError`` (the CLI reports the missing extra).
    """
    try:
        yield
    except ImportError, ProblemError:
        raise
    except Exception as exc:
        try:
            problem = map_exception(exc).error
        except Exception:
            # The mapping needs the loaded fork; if that failed, this is what is left.
            problem = ProblemError(ProblemCode.INTERNAL_ERROR)
        if problem.detail is None:
            problem = ProblemError(problem.code, f"{type(exc).__name__}: {exc}")
        raise problem from exc


async def _bounded[T](
    step: str,
    timeout_s: float,
    call: Awaitable[T],
    *,
    code: ProblemCode = ProblemCode.UPSTREAM_ERROR,
) -> T:
    """Await ``call`` for at most ``timeout_s``; our deadline becomes a problem.

    Any other exception, including the fork's own ``TimeoutError`` (aiohttp), is left for
    ``_fork_errors`` to map.
    """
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
    with _fork_errors():
        fork = load_fork(secrets_path)
        os.environ[fork_module("KeyBackup.shared_key_retrieval")._ENV_CLI_PROCESS] = "1"
        fork._configure_cli_logging(debug_flag=debug, env=os.environ)
        fork._RUN_OPTIONS.set(fork._RunOptions(reauth=reauth, account_check=account_check))
    return fork


async def sign_in(fork: ModuleType, *, reauth: bool) -> None:
    """Browser sign-in, bounded by ``PERSON_STEP_TIMEOUT_S``.

    A failed ``--reauth`` puts the cleared tokens back before it raises. The fork's sign-in
    blocks (Selenium), so it runs in a daemon thread: a thread cannot be killed, but after the
    bound the login fails and the process can exit while the thread is still waiting.
    """
    restore: Callable[[], None] | None = None
    try:
        with _fork_errors():
            if reauth:
                restore = fork._clear_stale_tokens_for_reauth()
            await _bounded("browser sign-in", PERSON_STEP_TIMEOUT_S, _in_daemon_thread(fork))
    except BaseException:
        if restore is not None:
            restore()
        raise


def _in_daemon_thread(fork: ModuleType) -> Awaitable[None]:
    """Run the fork's blocking ``_ensure_authenticated`` in a daemon thread."""
    loop = asyncio.get_running_loop()
    done: asyncio.Future[None] = loop.create_future()

    def settle(error: BaseException | None) -> None:
        if done.cancelled():
            return
        if error is None:
            done.set_result(None)
        else:
            done.set_exception(error)

    def work() -> None:
        error: BaseException | None = None
        try:
            fork._ensure_authenticated()
        except BaseException as exc:
            error = exc
        # The loop is gone if the bound ran out long ago.
        with contextlib.suppress(RuntimeError):
            loop.call_soon_threadsafe(settle, error)

    context = contextvars.copy_context()
    threading.Thread(target=context.run, args=(work,), daemon=True).start()
    return done


async def finish_login(fork: ModuleType) -> list[Device]:
    """AAS token, vault keys and push credentials; returns the account's devices."""
    with _fork_errors():
        return await _finish_login(fork)


async def _finish_login(fork: ModuleType) -> list[Device]:
    cache = fork._register_file_cache("")
    fcm = None
    try:
        async with new_http_session() as http:
            await _bounded("aas token", TOKEN_TIMEOUT_S, fork._ensure_aas_token(cache))
            with fork._deferred_writes(cache):
                # May reopen the browser and wait for the person.
                await _bounded("vault keys", PERSON_STEP_TIMEOUT_S, fork._ensure_vault_keys(cache))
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
