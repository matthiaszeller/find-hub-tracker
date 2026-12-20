"""Map exceptions from the vendored Google code to the gateway's problem codes."""

import asyncio
import logging
from collections.abc import Callable
from importlib import import_module

import aiohttp
from findhub_contract import AuthState, ProblemCode

from findhub_gateway.errors import AUTH_REQUIRED_DETAIL, ProblemError
from findhub_gateway.google.bootstrap import fork_module

_LOGGER = logging.getLogger(__name__)
_PUSH_STAGES = frozenset({"no_fcm_token", "fcm_registration_failed"})
_DECRYPT = "NovaApi.ExecuteAction.LocateTracker.decrypt_locations"
_EID_INFO = "SpotApi.GetEidInfoForE2eeDevices.get_eid_info_request"
_LOCATION_REQUEST = "NovaApi.ExecuteAction.LocateTracker.location_request"


def _attrs(module: str, *names: str) -> tuple[type[BaseException], ...]:
    mod = fork_module(module)
    return tuple(getattr(mod, name) for name in names)


def map_exception(
    exc: BaseException,
    on_auth_lost: Callable[[AuthState], None],
    on_push_failure: Callable[[], None],
) -> ProblemError:
    """Translate an exception raised by the fork into a ``ProblemError``.

    First match wins. ``asyncio.CancelledError`` is re-raised. Side effects: push problems
    call ``on_push_failure``; credential problems call ``on_auth_lost`` with the new state
    (``revoked`` or ``incomplete``).
    Fork exception classes are resolved by attribute lookup, so the fork must be loaded.
    """
    if isinstance(exc, asyncio.CancelledError):
        raise exc
    if isinstance(exc, ProblemError):
        return exc

    not_accepted = fork_module(_LOCATION_REQUEST).LocationRequestNotAcceptedError
    if isinstance(exc, not_accepted):
        if getattr(exc, "stage", None) in _PUSH_STAGES:
            on_push_failure()
            return ProblemError(ProblemCode.PUSH_UNAVAILABLE, "push listener has no FCM token")
        return ProblemError(ProblemCode.UPSTREAM_ERROR, f"locate not accepted: {exc.stage}")
    if isinstance(exc, RuntimeError) and "FCM receiver provider" in str(exc):
        on_push_failure()
        return ProblemError(ProblemCode.PUSH_UNAVAILABLE, "push listener is not registered")

    auth_failed = (
        *_attrs("NovaApi.nova_request", "NovaAuthPermanentError"),
        *_attrs("SpotApi.spot_request", "SpotAuthPermanentError"),
        *_attrs("Auth.token_retrieval", "InvalidAasTokenError"),
        import_module("homeassistant.exceptions").ConfigEntryAuthFailed,
    )
    if isinstance(exc, auth_failed):
        on_auth_lost(AuthState.REVOKED)
        detail = f"Google rejected the credentials. {AUTH_REQUIRED_DETAIL}"
        return ProblemError(ProblemCode.AUTH_REQUIRED, detail)
    if isinstance(exc, _attrs(_DECRYPT, "SharedKeyMissingError")):
        on_auth_lost(AuthState.INCOMPLETE)
        detail = f"the shared key is missing. {AUTH_REQUIRED_DETAIL}"
        return ProblemError(ProblemCode.AUTH_REQUIRED, detail)
    if isinstance(exc, _attrs(_DECRYPT, "DecryptionError")):
        return ProblemError(ProblemCode.DECRYPT_FAILED, type(exc).__name__)

    upstream = (
        *_attrs(_DECRYPT, "OwnerKeyLookupTransientError"),
        *_attrs("NovaApi.nova_request", "NovaError"),
        *_attrs("SpotApi.spot_request", "SpotError"),
        *_attrs(_EID_INFO, "SpotApiEmptyResponseError"),
        aiohttp.ClientError,
    )
    if isinstance(exc, TimeoutError):
        return ProblemError(ProblemCode.UPSTREAM_ERROR, "upstream request timed out")
    if isinstance(exc, upstream):
        return ProblemError(ProblemCode.UPSTREAM_ERROR, type(exc).__name__)
    if isinstance(exc, _attrs("exceptions", "MissingTokenCacheError", "MissingNamespaceError")):
        return ProblemError(ProblemCode.INTERNAL_ERROR, type(exc).__name__)

    _LOGGER.error("unmapped exception from the Google code", exc_info=exc)
    return ProblemError(ProblemCode.INTERNAL_ERROR)
