"""Adapter around the vendored GoogleFindMy-HA code.

Only this package imports ``findhub_gateway._vendor``. The vendored code is the
GoogleFindMy-HA fork, pinned to a tag and copied byte for byte by ``scripts/sync_fork.py``;
``bootstrap.py`` loads it.
"""
