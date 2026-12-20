"""Map exceptions from the vendored Google code to the gateway's problem codes."""

import asyncio
import logging
from collections.abc import Callable
from functools import cache
from importlib import import_module
from types import ModuleType
from typing import Any, NamedTuple

import aiohttp
from findhub_contract import AuthState, ProblemCode

from findhub_gateway.errors import AUTH_REQUIRED_DETAIL, ProblemError
from findhub_gateway.google.bootstrap import fork_module

_LOGGER = logging.getLogger(__name__)
_PUSH_STAGES = frozenset({"no_fcm_token", "fcm_registration_failed"})
_PROVIDER_MARKER = "FCM receiver provider"
_DECRYPT = "NovaApi.ExecuteAction.LocateTracker.decrypt_locations"
_EID_INFO = "SpotApi.GetEidInfoForE2eeDevices.get_eid_info_request"
_LOCATION_REQUEST = "NovaApi.ExecuteAction.LocateTracker.location_request"


class Mapped(NamedTuple):
    """The problem for an exception, and the credential state it implies, if any."""

    error: ProblemError
    auth_lost: AuthState | None = None


type _Rule = tuple[tuple[type[BaseException], ...], Callable[[Any], Mapped]]


def _attrs(module: str, *names: str) -> tuple[type[BaseException], ...]:
    mod = fork_module(module)
    return tuple(getattr(mod, name) for name in names)


def _not_accepted(exc: Any) -> Mapped:
    if exc.stage in _PUSH_STAGES:
        return Mapped(ProblemError(ProblemCode.PUSH_UNAVAILABLE, "push listener has no FCM token"))
    return Mapped(ProblemError(ProblemCode.UPSTREAM_ERROR, f"locate not accepted: {exc.stage}"))


def _auth_revoked(_: Any) -> Mapped:
    detail = f"Google rejected the credentials. {AUTH_REQUIRED_DETAIL}"
    return Mapped(ProblemError(ProblemCode.AUTH_REQUIRED, detail), AuthState.REVOKED)


def _shared_key_missing(_: Any) -> Mapped:
    detail = f"the shared key is missing. {AUTH_REQUIRED_DETAIL}"
    return Mapped(ProblemError(ProblemCode.AUTH_REQUIRED, detail), AuthState.INCOMPLETE)


def _timed_out(_: Any) -> Mapped:
    return Mapped(ProblemError(ProblemCode.UPSTREAM_ERROR, "upstream request timed out"))


def _named(code: ProblemCode) -> Callable[[Any], Mapped]:
    return lambda exc: Mapped(ProblemError(code, type(exc).__name__))


@cache
def _rules(fork_key: ModuleType) -> tuple[_Rule, ...]:
    """The mapping table, first match wins; built once per loaded fork.

    ``fork_key`` is a fork module, only there to key the cache: a reloaded fork has new classes.
    """
    return (
        (_attrs(_LOCATION_REQUEST, "LocationRequestNotAcceptedError"), _not_accepted),
        (
            (
                *_attrs("NovaApi.nova_request", "NovaAuthPermanentError"),
                *_attrs("SpotApi.spot_request", "SpotAuthPermanentError"),
                *_attrs("Auth.token_retrieval", "InvalidAasTokenError"),
                import_module("homeassistant.exceptions").ConfigEntryAuthFailed,
            ),
            _auth_revoked,
        ),
        (_attrs(_DECRYPT, "SharedKeyMissingError"), _shared_key_missing),
        (_attrs(_DECRYPT, "DecryptionError"), _named(ProblemCode.DECRYPT_FAILED)),
        ((TimeoutError,), _timed_out),
        (
            (
                *_attrs(_DECRYPT, "OwnerKeyLookupTransientError"),
                *_attrs("NovaApi.nova_request", "NovaError"),
                *_attrs("SpotApi.spot_request", "SpotError"),
                *_attrs(_EID_INFO, "SpotApiEmptyResponseError"),
                aiohttp.ClientError,
            ),
            _named(ProblemCode.UPSTREAM_ERROR),
        ),
        (
            _attrs("exceptions", "MissingTokenCacheError", "MissingNamespaceError"),
            _named(ProblemCode.INTERNAL_ERROR),
        ),
    )


def map_exception(exc: BaseException) -> Mapped:
    """Translate an exception raised by the fork into a problem; no side effects.

    ``asyncio.CancelledError`` is re-raised; a ``ProblemError`` passes through.
    """
    if isinstance(exc, asyncio.CancelledError):
        raise exc
    if isinstance(exc, ProblemError):
        return Mapped(exc)
    # Vendor workaround: the fork raises a bare RuntimeError when no receiver provider is
    # registered, so the message is all there is to match on.
    if isinstance(exc, RuntimeError) and _PROVIDER_MARKER in str(exc):
        return Mapped(ProblemError(ProblemCode.PUSH_UNAVAILABLE, "push listener is not registered"))
    for classes, build in _rules(fork_module(_LOCATION_REQUEST)):
        if isinstance(exc, classes):
            return build(exc)
    _LOGGER.error("unmapped exception from the Google code", exc_info=exc)
    return Mapped(ProblemError(ProblemCode.INTERNAL_ERROR))
