# find-hub-tracker

Tracks the location of Google Find Hub devices, keeps a history and sends
notifications when something happens.

**Status: the rewrite is functional** (gateway, tracker and CLI work end to end) on
the `rewrite` branch. Container images and compose files come later. Design and plan:
[`docs/rewrite/`](docs/rewrite/).

- `packages/gateway`: HTTP gateway to Google Find Hub (GPL-3.0; wraps
  vendored GoogleFindMy-HA protocol code)
- `packages/tracker`: polls the gateway, stores history, notifies
- `packages/contract`: shared API models and client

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

Run the gateway with the real backend, then the tracker:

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
| `LOG_LEVEL` | `INFO` | Log level |

Tracker:

| Variable | Default | Meaning |
|---|---|---|
| `GATEWAY_URL` | `http://gateway:8080/v1` | Gateway base URL including `/v1` |
| `GATEWAY_TOKEN` | unset | Bearer token for the gateway |
| `DATABASE_URL` | `sqlite:///data/tracker/tracker.db` | SQLAlchemy URL; only SQLite is tested and shipped |
| `POLL_INTERVAL_S` | `300` | Seconds between polling cycles |
| `LOCATE_TIMEOUT_S` | `65` | Gateway-side timeout per locate |
| `LOCATE_CONCURRENCY` | `2` | Devices located in parallel |
| `MOVE_THRESHOLD_M` | `100` | Minimum distance for a "moved" notification |
| `RETENTION_DAYS` | `90` | Fixes older than this are pruned |
| `HEALTHCHECKS_URL` | unset | Heartbeat URL pinged after each cycle |
| `NOTIFIER` | `log` | Notification backend (`log` only so far) |
| `LOG_LEVEL` | `INFO` | Log level |

Data lives under `data/` (git-ignored): `data/secrets/secrets.json` for credentials and
`data/tracker/tracker.db` for the tracker history (default database path, relative to
the working directory).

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
