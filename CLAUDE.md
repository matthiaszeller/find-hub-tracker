# find-hub-tracker (rewrite)

Two services in one uv workspace: a **gateway** (the only thing that talks to
Google Find Hub) and a **tracker** (polling, history, notifications), joined by
a small **contract** package. Design docs, authoritative:

- `docs/rewrite/repo-layout.md`: packages, modules, compose, host auth
- `docs/rewrite/gateway-api.md`: the HTTP contract
- `docs/rewrite/implementation-plan.md`: phases; work on one phase at a time
- `docs/rewrite/gateway-porting-options.md`: why the Google code is vendored as it is
- `docs/rewrite/orchestration.md`: who does what (agents, models)

Read the docs, not the old code. The pre-rewrite code is on `main` if ever
needed (`git show main:src/find_hub_tracker/<file>`).

## Commands

```bash
uv sync --all-packages      # install everything (make sync)
make check                  # ruff lint + format check, mypy, pytest: must pass
make fmt                    # autofix lint + format
uv run pytest packages/tracker/tests -k name   # focused tests
```

## Invariants

- `packages/tracker` and `packages/contract` never import `findhub_gateway`
  (enforced by ruff TID251 in their `ruff.toml`). The tracker reaches the
  gateway only over HTTP through `findhub_contract`. This is also the GPL
  boundary: only the gateway is GPL-3.0.
- Only `findhub_gateway/google/` imports `findhub_gateway/_vendor/`.
- `_vendor/` is copied unchanged from a pinned GoogleFindMy-HA tag by
  `packages/gateway/scripts/sync_fork.py`. Never edit files in it; work around
  them in `google/`. It is excluded from ruff and mypy.
- No `print` in source (ruff T20); use `logging`.
- No exception from the vendored Google code escapes the gateway as a crash,
  and no call waits without a timeout: everything maps to a problem code from
  `gateway-api.md`.
- Tests never touch the network or Google: use fakes and recorded fixtures.
- Secrets (`secrets.json`, `data/`) are never committed or logged.
- Python 3.15, mypy strict, line length 100.
