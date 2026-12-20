# Repository layout

One repository, a [uv workspace](https://docs.astral.sh/uv/concepts/projects/workspaces/)
with three packages and two container images. What runs where and how each package is built
is in [`docs/arch/`](../arch/overview.md); this page keeps what only it covers: the workspace
tree, compose, host login and file locations. Checked against `9ae2595`.

```
find-hub-tracker/
├── pyproject.toml            # workspace root: members + dev tools (ruff, mypy, pytest)
├── uv.lock                   # one lock file for the whole workspace
├── Makefile                  # make check: ruff, import-linter, mypy, pytest
├── compose.yaml              # gateway + tracker, volumes, healthcheck
├── .env.example              # copy to .env (git-ignored); read by both containers
├── README.md
├── CLAUDE.md                 # invariants and doc index
├── docs/
│   ├── arch/                 # architecture maps and diagrams (start at overview.md)
│   ├── rewrite/              # gateway-api.md (HTTP contract), this page, porting options
│   ├── refactor/             # refactor v2 plan and workflow
│   └── code-style.md         # the review rubric
├── scripts/                  # repo-level helpers
│
├── packages/
│   ├── contract/             # findhub-contract · MIT · no Google code
│   │   ├── pyproject.toml    #   deps: pydantic, httpx
│   │   ├── src/findhub_contract/   # models, errors, GatewayClient
│   │   └── tests/
│   │
│   ├── gateway/              # findhub-gateway · GPL-3.0 · the only code that talks to Google
│   │   ├── pyproject.toml    #   extra [auth]: selenium, undetected-chromedriver (host only)
│   │   ├── Dockerfile        #   installs without [auth]
│   │   ├── LICENSE
│   │   ├── scripts/          #   sync_fork.py, capture_fixtures.py
│   │   ├── src/findhub_gateway/
│   │   │   ├── api/ app/ services/ google/   # layers; see docs/arch/gateway.md
│   │   │   ├── demo.py errors.py clock.py    # demo backend, ProblemError, utcnow
│   │   │   └── _vendor/gfmy/ #   GoogleFindMy-HA protocol files, copied UNCHANGED
│   │   └── tests/
│   │
│   └── tracker/              # findhub-tracker · MIT · never sees Google secrets
│       ├── pyproject.toml
│       ├── Dockerfile        #   copies only contract and tracker: no gateway code
│       ├── src/findhub_tracker/
│       │   ├── app/ adapters/ services/ domain/ persistence/   # see docs/arch/tracker.md
│       │   └── errors.py
│       └── tests/            #   a fake gateway on httpx.MockTransport; no network
│
└── data/                     # git-ignored; bind-mounted by compose
    ├── secrets/secrets.json  #   written by findhub-auth on the host; the gateway mounts it read-write
    └── tracker/tracker.db    #   SQLite, tracker only
```

Each package has its own `ruff.toml`; the tracker's and the contract's ban importing
`findhub_gateway` (the GPL boundary), and `packages/gateway` and `packages/tracker` each have an
`.importlinter` with their layer order. Entry points: `findhub-gateway` and `findhub-auth`
(gateway), `findhub-tracker` (tracker).

## Why three packages

- **contract** is the seam. Both sides import the same pydantic models, so the API cannot drift,
  and it carries no GPL code, so the tracker stays MIT.
- **gateway** holds everything Google-specific and everything GPL. Its only output is the contract.
- **tracker** holds everything that is ours: scheduling, history, rules, notifications. It uses the
  contract's `GatewayClient`; its tests run it on a fake gateway.

## The Google layer: `_vendor/gfmy/` + `google/`

The protocol code comes from [GoogleFindMy-HA](https://github.com/BSkando/GoogleFindMy-HA)
(GPL-3.0, a maintained derivative of GoogleFindMyTools, which is unmaintained and broken against
Google's API). Why this shape, with numbers: [gateway-porting-options.md](gateway-porting-options.md).

- **Copied unchanged.** `scripts/sync_fork.py --ref <tag>` copies a fixed file list from a pinned
  fork tag. We choose files and never edit inside them. `_vendor/gfmy/UPSTREAM.md` records the
  tag, commit and file list.
- **Closed import set.** The script fails if the copied files import a module outside the list.
- **One seam.** Only `google/` imports `_vendor/`; how it wires the fork is in
  [`docs/arch/gateway.md`](../arch/gateway.md).
- **Excluded from our tooling.** `_vendor/` is skipped by ruff and mypy and tested only through
  `google/`.

Updating the fork: see "Updating the vendored fork" in the README.

## compose.yaml

`compose.yaml` is the source of truth; read it rather than a copy here. In short:

- Two services built from the repo root with `packages/<name>/Dockerfile`; no published ports.
- `gateway` mounts `./data/secrets` at `/data/secrets` read-write (FCM may re-register), takes
  `SECRETS_PATH` from compose and everything else from `.env`, and has an HTTP health check
  against `/v1/health`.
- `tracker` mounts `./data/tracker` at `/data`, gets `GATEWAY_URL` and `DATABASE_URL` from
  compose, the rest from `.env`, and starts after the gateway has started (not when it is
  healthy: a gateway down for auth must not stop the tracker from alerting).
- Plain Docker does not restart a container just because it is unhealthy. The gateway's watchdog
  first nudges and restarts the push listener itself and, if it stays down for
  `PUSH_EXIT_AFTER_S`, exits the process; `restart: unless-stopped` then
  restarts the container.

## Host-side auth

```bash
uv run --package findhub-gateway --extra auth findhub-auth --out data/secrets/secrets.json
```

This wraps the fork's standalone login flow: it runs the browser flows (account token, then the
shared encryption key), fetches the owner key and FCM credentials, and writes a complete secrets
file. It needs Chrome, so run it on a machine that has one; on a headless server, run it on a
laptop and copy the file over. `--check` verifies an existing file without a browser and
`--reauth` redoes the login. Details and exit codes: the README.
