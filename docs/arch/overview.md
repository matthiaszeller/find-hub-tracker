# Architecture overview

Checked against `9ae2595`.

Two long-running containers do the work. The **gateway** (`findhub_gateway`, GPL-3.0) is the
only process that talks to Google Find Hub; it serves a small authenticated HTTP API. The
**tracker** (`findhub_tracker`, MIT) polls that API, stores the history in SQLite, decides
when something is worth a notification and pings an optional heartbeat URL. The two share only
the **contract** (`findhub_contract`, MIT): the wire models, the problem codes and the
`GatewayClient` the tracker uses. The tracker image does not contain a line of gateway code,
and import rules keep it that way: the GPL boundary is the HTTP call. Google login needs a
browser, so it runs once on the host as `findhub-auth` and leaves `secrets.json` for the
gateway.

## O1: Containers and connections

Derived from: `compose.yaml`, `packages/*/Dockerfile`, `packages/*/pyproject.toml`
(`license`, `[project.scripts]`), `packages/gateway/src/findhub_gateway/app/auth_cli.py`,
`google/session.py`, `google/fcm.py`, `findhub_tracker/app/wiring.py`,
`app/commands.py`, `adapters/heartbeat.py`, `adapters/log_notifier.py`.

```mermaid
flowchart LR
  owner(["Owner"])

  subgraph Host["Host"]
    auth["findhub-auth<br/>one-shot, auth extra"]:::gpl
    chrome["Chrome"]
    secrets[("secrets.json<br/>Google credentials")]
    envfile[(".env<br/>GATEWAY_TOKEN, settings")]
    db[("tracker.db<br/>SQLite")]

    subgraph Compose["compose network, no published ports"]
      gw["gateway<br/>findhub-gateway<br/>GPL-3.0"]:::gpl
      subgraph Trc["tracker container, MIT"]
        tr["findhub-tracker run"]
        cli["findhub-tracker<br/>status, history, export"]
      end
    end
  end

  subgraph Internet["Internet"]
    google["Google APIs<br/>auth, Nova, Spot"]
    fcm["Google FCM<br/>push"]
    hc["Heartbeat URL<br/>optional"]
  end

  logs["container logs<br/>NOTIFIER=log"]

  owner -->|"runs once, --reauth"| auth
  owner -.->|"docker compose exec"| cli
  auth -->|"drives sign-in"| chrome
  chrome -->|"login"| google
  auth -->|"writes"| secrets
  secrets <-->|"reads, FCM re-register"| gw
  envfile -.->|"env_file"| gw
  envfile -.->|"env_file"| tr
  tr -->|"HTTP /v1, Bearer"| gw
  cli -.->|"/v1/health"| gw
  gw -->|"HTTPS: devices, locate"| google
  fcm -->|"push: locate results"| gw
  tr -->|"read, write"| db
  cli -.->|"read"| db
  tr -->|"ping per cycle"| hc
  tr -->|"notify"| logs

  classDef gpl stroke:#d9822b,stroke-width:3px
```

Orange border: GPL-3.0, runs `findhub_gateway` code. Everything else is MIT. Dashed edges are
optional or read-only paths. A locate result does not come back in Google's HTTPS response: the
gateway sends the request over HTTPS, and the result arrives later on the push connection that
the gateway itself opened to FCM.

| Node | What it is | Read more |
|---|---|---|
| `owner` | The only human: runs the login, inspects with the CLI | [`README.md`](../../README.md) |
| `auth` (`findhub-auth`) | One-shot host CLI, `findhub_gateway.app.auth_cli:main`; needs the `auth` extra (selenium), so it never runs in a container | [`gateway.md`](gateway.md) |
| `chrome` | Local Chrome driven by selenium; why login cannot run in the gateway container | [`gateway.md`](gateway.md) |
| `secrets` | `data/secrets/secrets.json`: Google credentials, written by `findhub-auth`, mounted read-write into the gateway (FCM may re-register). Never committed or logged | [`gateway.md`](gateway.md) |
| `envfile` | `.env` (from `.env.example`): `GATEWAY_TOKEN`, `HEALTHCHECKS_URL` and the other settings, given to both containers by `env_file` | [`repo-layout.md`](../rewrite/repo-layout.md) |
| `gw` | The `gateway` container, `findhub-gateway` (`findhub_gateway.app.server:main`, FastAPI): `/v1/health`, `/v1/devices`, `/v1/devices/{id}/locate`. No published port; the bearer token is required only when `GATEWAY_TOKEN` is set (`/v1/health` is always open); unset means all routes are open | [`gateway.md`](gateway.md), [`gateway-api.md`](../rewrite/gateway-api.md) |
| `tr` | The `tracker` container, `findhub-tracker run` (`findhub_tracker.app.cli:main`): polls, stores, notifies. Reaches the gateway only through `GatewayClient` | [`tracker.md`](tracker.md), [`contract.md`](contract.md) |
| `cli` | `findhub-tracker status`, `history`, `export`, run with `docker compose exec` in the tracker container; reads the database and, for `status`, `/v1/health` | [`tracker.md`](tracker.md) |
| `db` | `data/tracker/tracker.db` (bind mount): the `devices` and `fixes` tables. Personal location data | [`tracker.md`](tracker.md) |
| `google` | Google auth, Nova and Spot APIs, called over HTTPS by the vendored fork | [`gateway.md`](gateway.md) |
| `fcm` | Google FCM push: carries the locate results; the gateway's watchdog and the `degraded` health state exist because of it | [`gateway.md`](gateway.md) |
| `hc` | Optional `HEALTHCHECKS_URL`, a plain GET (or `/fail`) per cycle through `Heartbeat`, on its own httpx client without the token | [`tracker.md`](tracker.md) |
| `logs` | Notifications go to the log through `LogNotifier` (`NOTIFIER=log`, the only notifier so far) | [`tracker.md`](tracker.md) |

Dev mode (`GATEWAY_BACKEND=fake`) has the same picture with Google and FCM replaced by two
demo devices; without Docker both processes run with `uv run`, see the README.

## Follow one locate

One device, one cycle, through the three packages in order. Each page has the sequence
diagram for its part.

1. [**The tracker starts a cycle**](tracker.md#one-poll-cycle): the scheduler runs
   `PollCycle`, which lists the devices and asks `GatewayClient` to locate each one.
2. [**The client crosses the boundary**](contract.md#one-call-across-the-boundary):
   `GatewayClient.locate` sends the authenticated request, applies its own timeout and turns
   a problem response into a typed error or a `LocateResult`.
3. [**The gateway answers**](gateway.md#locate-request): the route calls
   `LocateService.locate`, which calls the fork through `GoogleBackend`, waits for the push
   result within the locate timeout and returns a contract model or a problem code. That
   diagram draws two callers to show coalescing; the tracker is Caller A.

After step 3 the answer travels back up: the tracker stores the fixes, applies the alert
rules, notifies and pings the heartbeat (all in step 1's page).

## Where to read next

- [`tracker.md`](tracker.md): the tracker's layers, one poll cycle, alert rules, stored data.
- [`gateway.md`](gateway.md): the gateway's layers and the fork door, lifecycle, locate,
  push watchdog, host login, timeouts and problem codes.
- [`contract.md`](contract.md): the shared client and models, and what each problem code means
  to the tracker.

Related: [`gateway-api.md`](../rewrite/gateway-api.md) (the HTTP contract),
[`repo-layout.md`](../rewrite/repo-layout.md) (workspace, compose, host auth),
[`code-style.md`](../code-style.md) (the rubric).
