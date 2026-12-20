# find-hub-tracker

Tracks the location of Google Find Hub devices, keeps a history and sends
notifications when something happens.

**Status: the rewrite is functional** (gateway, tracker and CLI work end to end), with
container images and a compose file. Design: [`docs/arch/`](docs/arch/overview.md),
[`docs/gateway-api.md`](docs/gateway-api.md) and [`docs/repo-layout.md`](docs/repo-layout.md).

- `packages/gateway`: HTTP gateway to Google Find Hub (GPL-3.0; wraps
  vendored GoogleFindMy-HA protocol code)
- `packages/tracker`: polls the gateway, stores history, notifies
- `packages/contract`: shared API models and client

## Architecture

What runs where, how the three packages connect and where the GPL boundary lies:
[`docs/arch/overview.md`](docs/arch/overview.md). From there, one map with diagrams per
package: [tracker](docs/arch/tracker.md), [gateway](docs/arch/gateway.md),
[contract](docs/arch/contract.md).

## Getting started

### 1. Prerequisites

- Python 3.15 and [uv](https://docs.astral.sh/uv/)
- For the real backend only: Google Chrome on the machine where you log in (one time)

### 2. Install

```bash
git clone <this repo> && cd find-hub-tracker
uv sync --all-packages
```

### 3. Try it without Google (fake backend)

The fake backend serves two demo devices ("Keys" and "Bag") that move slightly on
every locate. Use two terminals.

Terminal 1, the gateway (loopback only, port 8080):

```bash
GATEWAY_BACKEND=fake GATEWAY_TOKEN=dev-token GATEWAY_HOST=127.0.0.1 \
  uv run findhub-gateway
```

Terminal 2, the tracker (polls every 20 s here, so you do not wait 5 minutes):

```bash
export GATEWAY_URL=http://127.0.0.1:8080/v1 GATEWAY_TOKEN=dev-token
export DATABASE_URL=sqlite:///data/tracker/tracker.db POLL_INTERVAL_S=20
uv run findhub-tracker run
```

Terminal 3, after the first cycle (the exports above are needed here too):

```bash
export GATEWAY_URL=http://127.0.0.1:8080/v1 GATEWAY_TOKEN=dev-token
export DATABASE_URL=sqlite:///data/tracker/tracker.db
uv run findhub-tracker status
uv run findhub-tracker history Keys --limit 5
uv run findhub-tracker export --format csv --out fixes.csv
```

Stop both with Ctrl+C.

### 4. Use your Google account

Log in once on a machine with Chrome. This writes `data/secrets/secrets.json`;
it holds your Google credentials and must never be committed or shared.

```bash
uv run --package findhub-gateway --extra auth findhub-auth --out data/secrets/secrets.json
uv run findhub-auth --out data/secrets/secrets.json --check   # verify it works (no browser)
```

Exit codes: 0 ok, 1 missing `auth` extra, 2 credentials not ok, 4 a login step timed out.

Run the gateway with the real backend, then the tracker. **Only one gateway may run per Google
login**: two (for example a local one and the compose stack) take turns knocking each other's push
connection off, and locates time out. Stop the stack (`docker compose stop`) before running one by
hand. Right after start, health is `degraded` for about 20 s until the push channel's first message.


```bash
GATEWAY_TOKEN=change-me GATEWAY_HOST=127.0.0.1 \
  SECRETS_PATH=data/secrets/secrets.json uv run findhub-gateway
```

```bash
export GATEWAY_URL=http://127.0.0.1:8080/v1 GATEWAY_TOKEN=change-me
export DATABASE_URL=sqlite:///data/tracker/tracker.db
uv run findhub-tracker run
```

If Google revokes the login, `findhub-tracker status` shows the gateway auth state and
the tracker notifies you. Re-authenticate with
`uv run --package findhub-gateway --extra auth findhub-auth --out data/secrets/secrets.json --reauth`, then restart the gateway.

### 5. Configuration

Environment variables, no prefix. The tracker also reads a `.env` file in its working
directory; real environment variables win.

Gateway:

| Variable | Default | Meaning |
|---|---|---|
| `GATEWAY_BACKEND` | `google` | `google` or `fake` (demo devices) |
| `GATEWAY_TOKEN` | unset | Bearer token clients must send; set it |
| `GATEWAY_HOST` | `0.0.0.0` | Bind address |
| `GATEWAY_PORT` | `8080` | Bind port |
| `SECRETS_PATH` | `/data/secrets/secrets.json` | Google credentials file |
| `MAX_CONCURRENT_LOCATES` | `4` | Parallel locate requests |
| `DEVICE_CACHE_TTL_S` | `300` | Seconds the device list is cached |
| `DEVICES_TIMEOUT_S` | `60` | Timeout for fetching the device list |
| `PUSH_CHECK_INTERVAL_S` | `15` | Push listener watchdog tick |
| `PUSH_STARTUP_GRACE_S` | `60` | Grace period before the watchdog acts |
| `PUSH_NUDGE_AFTER_S` | `60` | Push listener down this long: nudge it |
| `PUSH_RESTART_AFTER_S` | `180` | Down this long: restart it |
| `PUSH_START_TIMEOUT_S` | `30` | Timeout for the backend start at gateway startup |
| `PUSH_RESTART_TIMEOUT_S` | `30` | Timeout for one listener restart |
| `PUSH_RESTART_BACKOFF_MAX_S` | `600` | Maximum backoff between restarts |
| `PUSH_EXIT_AFTER_S` | `900` | Down this long: exit so compose restarts the container |
| `LOG_LEVEL` | `INFO` | Log level |
| `FORK_LOG_LEVEL` | `WARNING` | Log level of the vendored Google code |

Tracker:

| Variable | Default | Meaning |
|---|---|---|
| `GATEWAY_URL` | `http://gateway:8080/v1` | Gateway base URL including `/v1` |
| `GATEWAY_TOKEN` | unset | Bearer token for the gateway |
| `DATABASE_URL` | `sqlite:///data/tracker/tracker.db` | only `sqlite://` URLs are accepted (rewritten to the async driver); other schemes fail at startup |
| `POLL_INTERVAL_S` | `300` | Seconds between polling cycles |
| `RETRY_INTERVAL_S` | `30` | After a skipped cycle (gateway not ready), seconds between `/health` probes; a ready gateway triggers a cycle at once. Must be > 0; no probing if >= `POLL_INTERVAL_S` |
| `LOCATE_TIMEOUT_S` | `65` | Gateway-side timeout per locate, 5 to 120; the tracker refuses to start otherwise |
| `LOCATE_CONCURRENCY` | `2` | Devices located in parallel |
| `MOVE_THRESHOLD_M` | `100` | Minimum distance for a "moved" notification |
| `LOCATE_FAIL_THRESHOLD` | `3` | Consecutive failed locates before a locate-failing alert |
| `GATEWAY_DOWN_AFTER_CYCLES` | `2` | Failed cycles before the gateway is reported down |
| `RETENTION_DAYS` | `90` | Fixes older than this are pruned |
| `HEALTHCHECKS_URL` | unset | Heartbeat URL pinged after each cycle |
| `NOTIFIER` | `log` | Notification backend (`log` only so far) |
| `LOG_LEVEL` | `INFO` | Log level |

Data lives under `data/` (git-ignored): `data/secrets/secrets.json` for credentials and
`data/tracker/tracker.db` for the tracker history (default database path, relative to
the working directory).

## Docker deployment

Two containers, `gateway` (no published ports) and `tracker`, from `compose.yaml`.
The gateway reads `data/secrets/secrets.json`; the tracker writes
`data/tracker/tracker.db`. Both containers run as UID 1000; build with
`--build-arg UID=<id>` (or set it under `build.args`) if your user differs.

```bash
uv run --package findhub-gateway --extra auth findhub-auth --out data/secrets/secrets.json
cp .env.example .env                  # set GATEWAY_TOKEN at least
mkdir -p data/tracker                 # else Docker creates it as root
docker compose up -d
docker compose exec tracker findhub-tracker status
docker compose logs -f
```

- **Dev mode, no Google account:** put `GATEWAY_BACKEND=fake` in `.env` (two demo devices);
  `POLL_INTERVAL_S=20` shortens the cycle.
- **Re-authentication** (Google revoked the login, `status` shows auth required): run the
  `findhub-auth` command above on the host (add `--reauth`), then
  `docker compose restart gateway`.
- **CLI inside the container:** `docker compose exec tracker findhub-tracker history Keys`,
  `... export --format csv`.
- Images do not contain `data/`, `.env` or `auth.txt` (see `.dockerignore`), and the gateway
  image is built without the browser-login extra.

## Development

```bash
uv sync --all-packages
make check
make fmt
```

### Capturing live fixtures

After a fork update or a Google-side change, re-capture real fork output so the mapping
tests run against reality (run on the host, with your real credentials):

```bash
uv run python packages/gateway/scripts/capture_fixtures.py \
    --secrets data/secrets/secrets.json --locate 0 1 2 3 4
```

The script lists the devices with their indices; `--locate` takes names or indices and is
optional. Only anonymized data is written, to
`packages/gateway/tests/google/fixtures/fork-<tag>/` (raw data never touches disk). Review the
JSON files by eye before committing them. `make check` fails on a capture whose fork tag no
longer matches the pinned one.

Pass every device to `--locate` so the capture holds as many row shapes as possible. The
current capture (`fork-1.11.0`) has own `LAST_KNOWN` reports and one `metadata_only` row
without coordinates.

TODO: capture crowd-sourced rows (`is_network_report: true`) and rows with a
`semantic_name`. These only come back when a tag is away from your phone, for example left
at a friend's place or at a named place. Until then, those shapes are tested only with
hand-built rows.

### Updating the vendored fork

The Google protocol code in `packages/gateway/src/findhub_gateway/_vendor/` is copied
unchanged from a pinned GoogleFindMy-HA tag. To move to a new one:

1. `uv run python packages/gateway/scripts/sync_fork.py --ref <tag>` (add `--clone <dir>` for
   an existing local clone, or `--url <repo>`), then
   `uv run python packages/gateway/scripts/sync_fork.py --verify`.
   A fork's release tag sits one commit before its release commit: check that the tag
   really contains the changes you want.
2. `make check`. Read the vendored `DeprecationWarning` report in the pytest output (shown,
   not fatal); our own code must stay warning-free.
3. Review the fork's `main.py` diff: the gateway's `google/bootstrap.py` and `google/session.py`
   mirror how it wires the fork.
4. Re-capture live fixtures into a new `fork-<tag>/` folder (previous section) and review
   them by eye.
5. Run the live smoke checklist below.

### Manual live smoke test

With real credentials, on the host (not in CI):

- [ ] `uv run --package findhub-gateway --extra auth findhub-auth --out data/secrets/secrets.json --check`
  reports the credentials as ok.
- [ ] Start the gateway (or `docker compose up -d`); `GET /v1/health` reports auth `ok` and
  push `connected: true`.
- [ ] List devices: `GET /v1/devices` shows your tags with sane names.
- [ ] Locate one tag: `POST /v1/devices/<id>/locate` returns coordinates, or a clear problem
  code (`locate_timeout` is normal for a tag out of range).
- [ ] `findhub-tracker status` shows the fix after one cycle.

`capture_fixtures.py` (see "Capturing live fixtures") covers the first three steps and
writes anonymized output, so it can serve as the smoke test.

### Known issues

- **Locate may return a stale fix.** In the first live run (2026-12-19), every locate
  returned within about 1 s with the same reports as before: the phone's last fix stayed at
  the same time across cycles 12 minutes apart (`new_fixes=0`). Either Google does not
  refresh a device that isn't moving, or the gateway returns the last known report without
  waiting for the fresh one that the push channel should deliver. Not investigated yet.
