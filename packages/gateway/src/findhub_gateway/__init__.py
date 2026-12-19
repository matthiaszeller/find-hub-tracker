"""findhub-gateway: the only service that talks to Google Find Hub.

The tracker reaches the gateway over HTTP through the ``findhub_contract`` package. Only the
gateway is GPL-3.0, because it ships vendored GPL code. Later phases add the gateway's HTTP
API and Google adapter.

See docs/rewrite/repo-layout.md.
"""

from importlib.metadata import version

__version__ = version("findhub-gateway")
