"""The fork's token cache and one shared HTTP session, as the fork's CLI sets them up."""

import asyncio
import json
import logging
from pathlib import Path
from types import ModuleType
from typing import Any

import aiohttp
from findhub_contract import AuthState

from findhub_gateway.google.bootstrap import FORK_LOG_LEVEL, load_fork

_LOGGER = logging.getLogger(__name__)
_CONNECTION_LIMIT = 16


def _has_text(data: dict[str, Any], key: str) -> bool:
    value = data.get(key)
    return isinstance(value, str) and bool(value.strip())


def read_auth_state(path: Path) -> AuthState:
    """Classify the credentials in a ``secrets.json`` file.

    ``fcm_credentials`` are not required: the push receiver registers and writes them itself.

    Args:
        path: Path of the secrets file.

    Returns:
        ``missing`` if the file is absent, unreadable, not a JSON object or has no account
        token; ``incomplete`` if an account token exists but ``shared_key`` does not;
        otherwise ``ok``.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return AuthState.MISSING
    if not isinstance(data, dict):
        return AuthState.MISSING
    if not (_has_text(data, "aas_token") or _has_text(data, "oauth_token")):
        return AuthState.MISSING
    if not _has_text(data, "shared_key"):
        return AuthState.INCOMPLETE
    return AuthState.OK


class GoogleSession:
    """Fork module, file-backed token cache and aiohttp session; valid between open and close."""

    main: ModuleType
    cache: Any
    http: aiohttp.ClientSession

    def __init__(self, secrets_path: Path, *, fork_log_level: str = FORK_LOG_LEVEL) -> None:
        self._secrets_path = secrets_path
        self._fork_log_level = fork_log_level
        self._override: AuthState | None = None
        self._opened = False

    async def open(self) -> None:
        """Load the fork, register the file cache and create the HTTP session."""
        # Blocking imports and file reads: in a thread so a caller's timeout can bound them.
        self.main = await asyncio.to_thread(load_fork, self._secrets_path, self._fork_log_level)
        self.cache = await asyncio.to_thread(self.main._register_file_cache, "")
        await self.main._clear_stale_adm_token(self.cache)
        # enable_cleanup_closed is a deprecated no-op on Python >= 3.12.7 and is left out.
        self.http = aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=_CONNECTION_LIMIT))
        self._opened = True

    @property
    def is_open(self) -> bool:
        """Whether ``open`` has completed and ``close`` has not run since."""
        return self._opened

    async def close(self) -> None:
        """Close the HTTP session and flush the cache; safe to call twice."""
        if not self._opened:
            return
        self._opened = False
        await self.http.close()
        try:
            await self.cache.close()
        except Exception:
            _LOGGER.warning("closing the token cache failed", exc_info=True)

    def auth_state(self) -> AuthState:
        """The file state, unless overridden by ``mark_revoked`` or ``mark_incomplete``."""
        if self._override is not None:
            return self._override
        return read_auth_state(self._secrets_path)

    def mark_revoked(self) -> None:
        """Report ``revoked`` until restart."""
        self._override = AuthState.REVOKED

    def mark_incomplete(self) -> None:
        """Report ``incomplete`` until restart."""
        self._override = AuthState.INCOMPLETE
