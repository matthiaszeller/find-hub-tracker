"""Adapter around the vendored GoogleFindMy-HA code.

Only this package imports ``findhub_gateway._vendor``. The vendored code is the
GoogleFindMy-HA fork, pinned to a tag and copied byte for byte by ``scripts/sync_fork.py``;
``bootstrap.py`` loads it.
"""

from findhub_gateway.google.backend import GoogleBackend
from findhub_gateway.google.fcm import FcmPushChannel
from findhub_gateway.google.login import finish_login, prepare_fork, sign_in
from findhub_gateway.google.session import GoogleSession, read_auth_state

__all__ = [
    "FcmPushChannel",
    "GoogleBackend",
    "GoogleSession",
    "finish_login",
    "prepare_fork",
    "read_auth_state",
    "sign_in",
]
