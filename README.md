# find-hub-tracker

Tracks the location of Google Find Hub devices, keeps a history and sends
notifications when something happens.

**Status: rewrite in progress** on the `rewrite` branch. Design and plan:
[`docs/rewrite/`](docs/rewrite/).

- `packages/gateway`: HTTP gateway to Google Find Hub (GPL-3.0; wraps
  vendored GoogleFindMy-HA protocol code)
- `packages/tracker`: polls the gateway, stores history, notifies
- `packages/contract`: shared API models and client

## Development

```bash
uv sync --all-packages
make check
```
