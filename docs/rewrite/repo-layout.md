# Rewrite — repository layout

One repository, a [uv workspace](https://docs.astral.sh/uv/concepts/projects/workspaces/)
with three packages and two container images.

```
find-hub-tracker/
├── pyproject.toml            # workspace root: members + dev tools (ruff, mypy, pytest)
├── uv.lock                   # one lock file for the whole workspace
├── compose.yaml              # gateway + tracker, volumes, healthchecks
├── .env.example
├── README.md
├── docs/
│   ├── architecture.md       # the diagram + the reasons behind it
│   └── gateway-api.md        # the HTTP contract
│
├── packages/
│   ├── contract/             # findhub-contract · MIT · no GFMT code
│   │   ├── pyproject.toml    #   deps: pydantic, httpx
│   │   └── src/findhub_contract/
│   │       ├── models.py     #   Device, LocateRequest, LocateResult, LocationReport, Health, Problem
│   │       └── client.py     #   async GatewayClient: devices(), locate(), health(); maps problems to exceptions
│   │
│   ├── gateway/              # findhub-gateway · GPL-3.0 · talks to Google
│   │   ├── pyproject.toml    #   deps: findhub-contract, fastapi, uvicorn, aiohttp, protobuf>=6.31,
│   │   │                     #   cryptography, ecdsa, pycryptodomex, grpclib, http-ece, pyscrypt, gpsoauth
│   │   │                     #   extra [auth]: selenium, undetected-chromedriver (host only)
│   │   ├── Dockerfile        #   installs without [auth]
│   │   ├── LICENSE           #   GPL-3.0
│   │   ├── scripts/
│   │   │   └── sync_fork.py  #   copy a pinned fork tag's file list into _vendor/gfmy/; fail on unknown imports
│   │   ├── src/findhub_gateway/
│   │   │   ├── settings.py   #   secrets path, port, token, timeouts, concurrency cap
│   │   │   ├── api.py        #   FastAPI routes; returns contract models; problem+json errors
│   │   │   ├── locate.py     #   LocateService: coalescing, concurrency cap, timeouts
│   │   │   ├── devices.py    #   device list + 5 min cache
│   │   │   ├── push.py       #   starts the fork's FCM receiver; watchdog; state for /v1/health
│   │   │   ├── google/       #   the adapter: the ONLY code that imports _vendor/
│   │   │   │   ├── bootstrap.py  # virtual package + fake homeassistant modules (as the fork's main.py does)
│   │   │   │   ├── session.py    # secrets file cache for entry "" + one aiohttp session per process
│   │   │   │   └── adapter.py    # fork calls -> contract models; fork exceptions -> problem codes
│   │   │   ├── auth_cli.py   #   `findhub-auth`: wraps the fork's standalone login flow (host only)
│   │   │   └── _vendor/gfmy/ #   GoogleFindMy-HA protocol files, copied UNCHANGED (see below)
│   │   └── tests/
│   │
│   └── tracker/              # findhub-tracker · your license · never sees secrets
│       ├── pyproject.toml    #   deps: findhub-contract, sqlalchemy, httpx
│       ├── Dockerfile
│       ├── src/findhub_tracker/
│       │   ├── settings.py   #   one typed settings object, built once in cli.py
│       │   ├── domain.py     #   pure dataclasses: LocationFix, Moved, SourceDown, …
│       │   ├── source.py     #   LocationSource protocol + GatewaySource (wraps GatewayClient)
│       │   ├── db.py         #   SQLAlchemy Core tables + engine setup
│       │   ├── store.py      #   save_fixes, last_fix, history, prune; rows <-> domain dataclasses
│       │   ├── rules.py      #   pure: (prev, cur) -> events; battery rules later
│       │   ├── notify.py     #   Notifier protocol (push notifications) + LogNotifier; no real backend yet
│       │   ├── heartbeat.py  #   optional Healthchecks ping after each cycle
│       │   ├── service.py    #   asyncio loop: poll -> store -> rules -> notifier; prune timer
│       │   └── cli.py        #   run | status | history | export
│       └── tests/            #   use a FakeSource; no gateway or network needed
│
└── data/                     # git-ignored; bind-mounted by compose
    ├── secrets/secrets.json  #   written by findhub-auth on the host; gateway mounts it read-write
    └── tracker/tracker.db    #   SQLite, tracker only
```

## Why three packages

- **contract** is the seam. Both sides import the same pydantic models, so the
  API cannot drift, and it carries no GPL code, so the tracker stays under your
  own license.
- **gateway** holds everything Google-specific and everything GPL. Its only
  output is the contract.
- **tracker** holds everything that is yours: scheduling, history, rules,
  notifications. It depends on the `LocationSource` protocol, not on HTTP, so
  its tests run with a fake source.

## Notifications

The tracker sends push notifications through one small interface; no real
backend is chosen yet.

```python
class Notifier(Protocol):
    async def send(self, n: Notification) -> None: ...

@dataclass(frozen=True)
class Notification:
    title: str
    body: str
    priority: Literal["low", "normal", "high"] = "normal"
    device_id: str | None = None
    url: str | None = None        # e.g. a map link
```

- `rules.py` produces domain events (`Moved`, `SourceDown`, `AuthRequired`, …);
  `service.py` turns them into `Notification`s and hands them to the notifier.
  Rules never know how a message is delivered.
- v1 ships only `LogNotifier`, which logs each notification. A real backend
  (ntfy, Gotify, Pushover, Apprise, Discord …) is one new class selected in
  `settings.py`; nothing else changes.
- A failed `send` is logged and never stops the poll loop.

## The Google layer: `_vendor/gfmy/` + `google/` (option 2b)

The protocol code comes from [GoogleFindMy-HA](https://github.com/BSkando/GoogleFindMy-HA)
(GPL-3.0, an actively maintained derivative of GoogleFindMyTools). Upstream
GoogleFindMyTools is unmaintained and currently broken against Google's API.
Details and numbers: [gateway-porting-options.md](gateway-porting-options.md).

Rules:

- **Copied unchanged.** `scripts/sync_fork.py <tag>` copies a fixed file list
  from a pinned fork tag: `Auth/`, `NovaApi/`, `SpotApi/`, `FMDNCrypto/`,
  `KeyBackup/`, `ProtoDecoders/`, ~10 helper modules, and `main.py`,
  `chrome_driver.py`, `browser_deps.py` for the auth extra (~61 runtime files,
  ~26k lines). We choose files, we never edit inside them. Dropped at file
  level: `PlaySound/`, `CreateBleDevice/`, `UploadPrecomputedPublicKeyIds/`,
  `fmdn_finder/`, `coordinator/`, `api.py`, the HA entity platforms.
- **Closed import set.** The script fails if the copied files import a module
  outside the list, so a new fork dependency is noticed at sync time.
- **One seam.** Only `google/` imports `_vendor/`. It does what the fork's own
  standalone CLI does: registers a virtual `custom_components.googlefindmy`
  package and fake `homeassistant.*` modules, keeps tokens in a JSON file,
  passes one shared `aiohttp` session, starts the FCM receiver with a stand-in
  coordinator, and maps fork exceptions to the API's problem codes.
- **Excluded from our tooling.** `_vendor/` is skipped by ruff, mypy and
  formatting; it is tested only through the adapter.
- **`_vendor/gfmy/UPSTREAM.md`** records the tag, commit and file list.

Updating: run `sync_fork.py <new tag>`, run the tests, and read the diff of the
fork's `main.py` between the two tags, since it touches the same seams as our
adapter.

## compose.yaml (sketch)

```yaml
services:
  gateway:
    build: packages/gateway
    volumes:
      - ./data/secrets:/data/secrets          # read-write: FCM may re-register
    environment:
      SECRETS_PATH: /data/secrets/secrets.json
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request,sys; sys.exit(urllib.request.urlopen('http://localhost:8080/v1/health').status != 200)"]
      interval: 60s
      retries: 3
      start_period: 60s
    restart: unless-stopped                   # restarts it when the process exits
    # no ports: reachable only from the tracker

  tracker:
    build: packages/tracker
    depends_on:
      gateway: { condition: service_started }  # not healthy: a gateway down for auth
                                                # must not stop the tracker from alerting
    volumes:
      - ./data/tracker:/data
    environment:
      GATEWAY_URL: http://gateway:8080/v1
      DATABASE_URL: sqlite:////data/tracker.db
    env_file: .env                            # notifier settings, Healthchecks URL
    restart: unless-stopped
```

Plain Docker does not restart a container just because it is unhealthy; the
healthcheck only reports. So the gateway's watchdog first nudges and restarts
the push listener itself, and if it is still down after 15 minutes it exits the
process, which `restart: unless-stopped` turns into a container restart.

## Host-side auth

```bash
uv run --package findhub-gateway --extra auth findhub-auth --out data/secrets/secrets.json
```

This wraps the fork's standalone login flow: it runs both browser flows (the
account token, then the shared encryption key), fetches the owner key and FCM
credentials, and writes a complete secrets file. On a headless server, run it
on a laptop and copy the file over (the fork's `docker-login/`, Chrome with
noVNC in a container, is a fallback).
