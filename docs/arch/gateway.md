# Map: `findhub_gateway` (`packages/gateway/src/findhub_gateway/`, without `_vendor/`)

Checked against `c1ccf39`.

The gateway is the only process that talks to Google Find Hub. It serves the `/v1` HTTP
contract ([`gateway-api.md`](../rewrite/gateway-api.md); wire models and problem codes are owned
by the [contract map](contract.md)) on top of the vendored GoogleFindMy-HA fork. It also ships
`findhub-auth`, a host-only CLI that runs the fork's browser login and writes `secrets.json`.
Two console scripts: `findhub-gateway` is `app.server:main`, `findhub-auth` is
`app.auth_cli:main`.

## Modules by layer

Layers are the `layers` contract of `packages/gateway/.importlinter`: a layer imports only the
ones below it.

| Layer | Modules | Responsibility |
|---|---|---|
| `app` | `app.server`, `app.auth_cli`, `app.wiring`, `app.settings` | Process entry and CLI. `server.main` reads what it needs to serve (log level, token, host, port) and owns `give_up`; `wiring` builds every object. |
| `api` | `api.app`, `api.routes`, `api.problems`, `api.security` | HTTP only: three routes, bearer-token dependency, RFC 9457 rendering. Builds nothing. |
| `google` | `google.backend`, `google.bootstrap`, `google.error_map`, `google.fcm`, `google.login`, `google.mapping`, `google.session` | The adapter around the fork. Implements the ports of `services`. `bootstrap` is the only code that loads the fork. |
| `demo` | `demo` | `DemoBackend`, served when `GATEWAY_BACKEND=fake`. |
| `services` | `services.ports`, `services.devices`, `services.locate`, `services.watchdog`, `services.health`, `services.runtime` | Use cases with no FastAPI and no fork: device cache, locate coalescing, push watchdog, health body, start and stop of the background work. `ports` holds `Backend`, `PushChannel`, `PushStatus`, `PushSnapshot`. |
| `errors` | `errors` | `ProblemError` (one problem code) and `locate_timeout`, the one builder of every `locate_timeout` title (three call sites). |
| `clock` | `clock` | `utcnow`. |

Outside `src/`: `scripts/sync_fork.py` (copies and verifies `_vendor/`) and
`scripts/capture_fixtures.py` (records anonymized fixtures); dev tools, not shown below.

## Layers and the fork door

Derived from: `packages/gateway/.importlinter` (layer order, fork-door contract), the imports of
every module under `src/findhub_gateway/`, `google/bootstrap.py` (`load_fork`, `fork_module`).

```mermaid
%% arch-check: gateway-layers
flowchart TB
    subgraph app["app"]
        app_server["app.server<br/>findhub-gateway, give_up"]
        app_auth_cli["app.auth_cli<br/>findhub-auth"]
        app_wiring["app.wiring<br/>build_services"]
        app_settings["app.settings<br/>GatewaySettings"]
    end
    subgraph api["api"]
        api_app["api.app<br/>create_app, lifespan"]
        api_routes["api.routes<br/>three routes"]
        api_problems["api.problems<br/>problem_response"]
        api_security["api.security<br/>require_token"]
    end
    subgraph google["google"]
        google_backend["google.backend<br/>GoogleBackend"]
        google_bootstrap["google.bootstrap<br/>load_fork, fork_module"]
        google_error_map["google.error_map<br/>map_exception"]
        google_fcm["google.fcm<br/>FcmPushChannel, ReceiverProxy"]
        google_login["google.login<br/>prepare_fork, sign_in, finish_login"]
        google_mapping["google.mapping<br/>fork rows to contract models"]
        google_session["google.session<br/>GoogleSession, read_auth_state"]
    end
    subgraph demo["demo"]
        demo_backend["demo<br/>DemoBackend"]
    end
    subgraph services["services"]
        services_ports["services.ports<br/>Backend, PushChannel"]
        services_devices["services.devices<br/>DeviceCatalog"]
        services_locate["services.locate<br/>LocateService"]
        services_watchdog["services.watchdog<br/>PushWatchdog"]
        services_health["services.health<br/>compose_health"]
        services_runtime["services.runtime<br/>GatewayServices"]
    end
    subgraph errors["errors"]
        errors_mod["errors<br/>ProblemError, locate_timeout"]
    end
    subgraph clock["clock"]
        clock_mod["clock<br/>utcnow"]
    end
    vendor["_vendor<br/>GPL fork copy, no __init__"]
    ext_contract["findhub_contract<br/>external, wire models and problem codes"]

    app -->|"serves"| api
    app -->|"builds"| google
    app -->|"builds"| demo
    app -->|"builds"| services
    app --> errors
    app --> clock
    api --> services
    api --> errors
    google -->|"implements Backend, PushChannel"| services
    google --> errors
    demo -->|"implements Backend"| services
    services --> errors
    services --> clock
    app --> ext_contract
    api --> ext_contract
    google --> ext_contract
    demo --> ext_contract
    services --> ext_contract
    errors --> ext_contract
    google_bootstrap -.->|"importlib, sys.modules"| vendor
```

Reading it:

- Edges are between layers (an edge from a subgraph means some module in it imports the other
  layer), except the dashed one. `findhub_contract` is external and drawn once with the layers
  that import it; see the [contract map](contract.md). Third parties: `fastapi` only in `api`
  (import-linter also allows `app`), `uvicorn` in `app.server`, `aiohttp` in `google`.
- Ports point inward: `services.ports` defines `Backend` and `PushChannel`; `google` and `demo`
  implement them, `services` never imports either.
- **The fork door.** Nothing statically imports `_vendor/` (it has no `__init__`, so the layer
  checker cannot see it; ruff TID251 bans it outside `google/`). `google.bootstrap` execs
  `_vendor/gfmy/main.py` as the virtual package `custom_components.googlefindmy` with
  `homeassistant` stubbed, and every other `google` module fetches fork code at call time with
  `fork_module("<dotted>")`. `app`, `api`, `demo`, `services`, `errors` and `clock` may not
  import `google.bootstrap`; `app` reaches `google` only through its package.
- `google.login` calls private fork functions on purpose; it is the one place that does.
- The fork is process-global: `load_fork` sets `GOOGLEFINDMY_SECRETS_PATH`, registers the fork in `sys.modules`, and the receiver provider is a module global.

## Process lifecycle

Derived from: `app/server.py` (`main`, `give_up`), `app/wiring.py` (`build_services`,
`assemble_services`), `api/app.py` (`create_app` lifespan), `services/runtime.py`
(`GatewayServices.running`, `STOP_TIMEOUT_S`), `google/backend.py` (`GoogleBackend.start`,
`stop`), `google/fcm.py` (`FcmPushChannel.start`, `stop`).

```mermaid
%% arch-check: gateway-lifecycle
sequenceDiagram
    participant S as app.server
    participant W as app.wiring
    participant R as services.runtime<br/>GatewayServices.running
    participant B as google.backend<br/>GoogleBackend
    participant C as google.fcm<br/>FcmPushChannel
    participant WD as services.watchdog<br/>PushWatchdog
    participant F as fork<br/>_vendor

    S->>W: build_services(GatewaySettings(), on_give_up=give_up)
    W->>B: creates GoogleSession(secrets_path, fork_log_level), FcmPushChannel(session), GoogleBackend(session, channel)
    W->>WD: creates PushWatchdog(backend.push_channel, timings, on_give_up)
    W->>R: creates GatewayServices(backend, watchdog, DeviceCatalog, LocateService(push=watchdog), start_timeout_s=push_start_timeout_s)
    Note over W: GATEWAY_BACKEND=fake builds DemoBackend instead: auth ok, push always healthy
    S->>R: uvicorn.run(create_app(services, token)): lifespan enters running()
    R->>B: start() within asyncio.timeout(start_timeout_s)
    B->>B: read_auth_state(secrets.json), once
    alt auth is not ok
        B-->>R: warning and return, push_channel() stays None
    else auth is ok
        B->>C: sets _push_started (private), then start()
        C->>F: session.open(): load_fork in a thread, file cache, HTTP session
        C->>F: _setup_fcm_receiver (private, shielded), register ReceiverProxy as provider
    end
    Note over R,B: a start that fails or times out is logged, never raised
    R->>WD: check_once(), then create_task(run())
    Note over R,WD: serving: see Locate request and the push watchdog below
    alt push unhealthy for push_exit_after_s
        WD->>S: on_give_up() is give_up(): SIGTERM to the own process
        Note over S: uvicorn shuts down, compose restarts the container
    end
    R->>WD: cancel the run task
    R->>B: stop() within asyncio.timeout(STOP_TIMEOUT_S)
    B->>C: stop(): late-setup wait and receiver stop, each RECEIVER_STOP_TIMEOUT_S
    B->>B: session.close()
```

- `create_app` builds nothing; it receives the finished `GatewayServices`.
- The start bound is its own setting: `start_timeout_s` is filled from `push_start_timeout_s`
  in `app.wiring` (default 30 s, like the restart bound).
- **Surprise: the push channel is offered before its start has succeeded.** When auth is ok,
  `_push_started` is set first, so `push_channel()` returns the channel even if its start then
  fails or times out; the watchdog sees it unhealthy and restarts it. Only a credential state
  that is not ok (at start, or lowered later by `map_exception`) makes `push_channel()` return
  `None`.
- **Surprise: auth state is read once.** `secrets.json` is read at `start`; after `findhub-auth`
  the gateway must be restarted (see the host login below).
- A start cut off by its timeout leaves the fork's receiver setup running; the next `stop`
  (restart or shutdown) waits for it, bounded, and stops what it built.

## Locate request

Derived from: `services/locate.py` (`LocateService.locate`, `_run`), `services/devices.py`
(`DeviceCatalog.get`), `google/backend.py` (`GoogleBackend.locate`), `google/fcm.py`
(`ReceiverProxy`), `google/error_map.py` (`map_exception`), `errors.py` (`locate_timeout`).
The HTTP side stops at the route, which parses the body and calls `LocateService.locate`; the
client side is in the contract map, [one call across the
boundary](contract.md#one-call-across-the-boundary).

```mermaid
%% arch-check: gateway-locate
sequenceDiagram
    participant A as Caller A<br/>route, timeout_s 65
    participant B as Caller B<br/>route, timeout_s 20
    participant LS as services.locate<br/>LocateService
    participant Cat as services.devices<br/>DeviceCatalog
    participant WD as services.watchdog<br/>PushWatchdog
    participant GB as google.backend<br/>GoogleBackend
    participant RP as google.fcm<br/>ReceiverProxy
    participant FG as fork and Google

    A->>LS: locate(device_id, timeout_s)
    LS->>Cat: get(device_id)
    Note over Cat: auth not ok: auth_required. Miss: one refresh, then device_not_found. List bounded by devices_timeout_s
    LS->>WD: is_ready()
    alt not ready
        LS-->>A: push_unavailable, FCM listener is not connected
    end
    Note over LS: first caller creates the shared task, waiters=1. A waits on shield(task) within its own timeout_s
    B->>LS: locate(device_id, timeout_s)
    Note over LS: B joins the running task, waiters=2, own deadline
    Note over LS: task _run (private): asyncio.timeout(MAX_LOCATE_TIMEOUT_S) around semaphore (max_concurrent_locates) and backend call
    LS->>GB: locate(device_id, name)
    GB->>RP: begin(device_id)
    GB->>FG: get_location_data_for_device(...)
    Note over FG: sends the request, waits for the FCM push at most LOCATION_REQUEST_TIMEOUT_S
    FG-->>RP: FCM push, marks device as seen
    FG-->>GB: rows
    alt rows empty
        GB->>RP: push_seen(device_id)
        Note over GB: seen: empty reports. Not seen: locate_timeout, no push within LOCATION_REQUEST_TIMEOUT_S
    else rows
        Note over GB: mapped reports
    else fork raises
        Note over GB: map_exception gives a ProblemError and may lower auth. push_unavailable then reaches LS
        LS->>WD: report_failure(), wakes the watchdog
    end
    Note over LS: B deadline passes first: locate_timeout within 20 s for B only, waiters=1, task continues
    GB-->>LS: reports, or ProblemError
    LS-->>A: LocateResult, deduplicated, newest first
    opt last waiter leaves before the task is done
        LS->>LS: task.cancel()
    end
```

- Two callers for one device share one fork call (coalescing). `ReceiverProxy`'s push-seen flag
  is per device and is only right because of that.
- **Surprise: three deadlines, smallest wins.** The caller's `timeout_s`, the shared task's
  `MAX_LOCATE_TIMEOUT_S` (queueing for the semaphore counts), and the fork's own
  `LOCATION_REQUEST_TIMEOUT_S`. All `locate_timeout` titles come from `errors.locate_timeout`, which writes the limit that
  fired ("within 20 s", "within 30 s", "within 120 s").
- **Surprise: the not-ready refusal does not wake the watchdog.** Only a `push_unavailable`
  raised inside the shared task calls `report_failure`.
- Not shown: Nova/Spot protocol, decoding and decryption, `google.mapping` field mapping, the
  bearer-token check (`unauthorized` row below).

## Push watchdog

Derived from: `services/watchdog.py` (`PushWatchdog.check_once`, `_restart`, `status`,
`WatchdogTimings`, `RESTART_BACKOFF_START_S`), `services/health.py` (`compose_health`),
`app/wiring.py` (`watchdog_timings`), `app/settings.py` (defaults).

```mermaid
%% arch-check: gateway-watchdog
stateDiagram-v2
    [*] --> NoChannel
    NoChannel --> Grace: channel offered, not healthy
    NoChannel --> Healthy: channel offered, healthy
    Grace --> Healthy: healthy
    Grace --> Unhealthy: push_startup_grace_s elapsed
    Healthy --> Unhealthy: not healthy
    Unhealthy --> Healthy: healthy
    Unhealthy --> Restarting: push_restart_after_s or supervisor down twice, and backoff elapsed
    Restarting --> Unhealthy: restart done or failed, bounded by push_restart_timeout_s
    Unhealthy --> GaveUp: push_exit_after_s, on_give_up once
    GaveUp --> Healthy: healthy again, flag cleared
    Healthy --> NoChannel: auth lowered, push_channel is None
    Unhealthy --> NoChannel: auth lowered, push_channel is None

    note right of NoChannel : is_ready false, status degraded. No grace, no give-up. Health body is down while auth is not ok
    note right of Grace : not ready, degraded. push_startup_grace_s 60 s
    note right of Healthy : is_ready true, status ok
    note right of Unhealthy : not ready, degraded. Nudge from push_nudge_after_s 60 s. Age counts from the first unhealthy check
    note right of Restarting : push_restart_after_s 180 s, push_restart_timeout_s 30 s. Backoff RESTART_BACKOFF_START_S 30 s doubles up to push_restart_backoff_max_s 600 s, reset by healthy
    note right of GaveUp : not ready, status down. push_exit_after_s 900 s, then give_up in the lifecycle diagram
```

- A check runs every `push_check_interval_s` (15 s) or at once on `report_failure`.
- The fork's supervisor is briefly not running while it reconnects by itself, so only a second
  such check in a row counts; after a restart the new receiver gets the same one-check allowance.
- The grace applies only until the channel has been healthy once. After that an unhealthy check
  goes straight to `Unhealthy`.
- **Surprise: with no channel the watchdog idles.** While `push_channel()` is `None` (auth not
  ok, or no start yet) it never restarts or gives up; the overall health is `down` only
  because `compose_health` checks the auth state first.
- The fork's own reconnect loop is not drawn; the watchdog sees two bits of it
  (`healthy`, `supervisor_running`) in `PushSnapshot`.

## Host login

Derived from: `app/auth_cli.py` (`run`, `EXIT_*`), `google/login.py` (`prepare_fork`, `sign_in`,
`finish_login`, `_bounded`, `_stop`, timeout constants), `google/fcm.py`
(`RECEIVER_STOP_TIMEOUT_S`), `google/session.py` (`read_auth_state`).

```mermaid
%% arch-check: gateway-login
flowchart TD
    check{"--check given?"}
    state["read_auth_state<br/>EXIT_OK 0 if ok, else EXIT_INCOMPLETE 2"]
    extra{"selenium and undetected_chromedriver importable?"}
    signin["prepare_fork, then sign_in: browser<br/>PERSON_STEP_TIMEOUT_S 15 min<br/>--reauth restores cleared tokens on failure"]
    aas["aas token<br/>TOKEN_TIMEOUT_S 60 s"]
    vault["vault keys: may reopen the browser<br/>PERSON_STEP_TIMEOUT_S 15 min"]
    adm["adm token<br/>CACHE_TIMEOUT_S 10 s"]
    rcv["push receiver<br/>PUSH_RECEIVER_TIMEOUT_S 60 s"]
    reg["push registration<br/>PUSH_REGISTRATION_TIMEOUT_S 90 s"]
    dev["device list<br/>DEVICE_LIST_TIMEOUT_S 60 s"]
    stop["always: stop receiver RECEIVER_STOP_TIMEOUT_S 5 s, close cache CACHE_TIMEOUT_S 10 s"]
    exit1(["EXIT_MISSING_EXTRA 1"])
    exit4(["EXIT_LOGIN_FAILED 4"])
    gw["gateway: reads secrets.json once at start"]

    check -->|"yes"| state
    check -->|"no"| extra
    extra -->|"no"| exit1
    extra -->|"yes"| signin
    signin -.->|"ImportError"| exit1
    signin -.->|"ProblemError"| exit4
    vault -.->|"ProblemError"| exit4
    signin --> aas --> vault --> adm --> rcv --> reg --> dev --> stop --> state
    aas -.->|"ProblemError"| exit4
    adm -.->|"ProblemError"| exit4
    rcv -.->|"ProblemError"| exit4
    reg -.->|"ProblemError"| exit4
    dev -.->|"ProblemError"| exit4
    state -.->|"restart the gateway"| gw

    classDef person fill:#ffe9a8,stroke:#a67c00
    class signin,vault person
```

- Yellow steps wait for a person; they share one generous bound, `PERSON_STEP_TIMEOUT_S`
  (15 min), and exit 4 with a message that names the step.
- Every other bounded step turns its timeout into a `ProblemError` (exit 4), and every other
  exception the fork raises in `prepare_fork`, `sign_in` or `finish_login` goes once through
  `map_exception` into a `ProblemError`: exit 4 with a one-line message (an unknown exception also logs its traceback, as a defect report). The
  fork's own `SystemExit` codes and Ctrl-C pass through, and an `ImportError` is the missing
  browser extra (exit 1).
- A blocking call cannot be cancelled. The sign-in runs in a daemon thread, so the process can
  exit after its bound. After the vault bound the message can come up to about 5 min late
  (`asyncio.run` waits for the default executor) and the exit is limited by the fork's own
  Selenium waits; there is no `os._exit`, which would skip the `atexit` hook that closes Chrome.
  Ctrl-C or a timeout skips the fork's driver shutdown: Chrome is still closed, but its temp
  profile (after a timeout also chromedriver) may be left behind. Threads the fork starts itself
  (the gpsoauth exchange in the aas step) can delay the exit after their timeout fired.
- Not shown: Selenium and Chrome driving, token-cache keys, the fork's CLI logging.

## Timeout ladder

Derived from: `services/locate.py`, `services/devices.py`, `services/runtime.py`,
`services/watchdog.py`, `google/backend.py`, `google/fcm.py`, `app/settings.py`,
`findhub_contract` constants. Watchdog intervals are in the push watchdog diagram, login timeouts
in the host login diagram, the client's HTTP timeout in the contract map.

<!-- arch-check: gateway-timeouts -->
| Name | Value | Set by | Bounds | On expiry |
|---|---|---|---|---|
| `DEFAULT_LOCATE_TIMEOUT_S` | `65 s` | contract; the caller's `LocateRequest.timeout_s` (5 to 120) | one caller's wait in `LocateService.locate` | `locate_timeout`, title with the caller's own limit; the shared task keeps running unless that caller was the last waiter |
| `MAX_LOCATE_TIMEOUT_S` | `120 s` | contract | the shared task in `LocateService._run`, semaphore queueing included | `locate_timeout` "within 120 s" for every waiter |
| `LOCATION_REQUEST_TIMEOUT_S` | `30 s` | the fork (`_vendor` `const.py`), read by `GoogleBackend.locate` | the fork's own wait for the FCM push | fork returns no rows; no push seen gives `locate_timeout` "within 30 s", a push seen gives an empty result |
| `devices_timeout_s` | `60 s default` | `GatewaySettings`, via `app.wiring` | `DeviceCatalog.list` backend call | `upstream_error` "Device list took longer than 60 s" |
| `push_start_timeout_s` | `30 s default` | `GatewaySettings`, via `app.wiring` | `GatewayServices.running`'s `backend.start()` | logged, watchdog takes over |
| `push_restart_timeout_s` | `30 s default` | `GatewaySettings`, via `app.wiring` | one `PushChannel.restart()` | logged, next check tries again |
| `STOP_TIMEOUT_S` | `15 s` | `services.runtime` constant | `backend.stop()` at shutdown: the receiver stop (up to 2 x `RECEIVER_STOP_TIMEOUT_S`) and the session close | logged, shutdown continues; compose `stop_grace_period` is 30 s so Docker's default 10 s does not kill it first |
| `RECEIVER_STOP_TIMEOUT_S` | `5 s` | `google.fcm` constant | each of: receiver `async_stop()`, and waiting for a half-built setup | logged; a late setup stops its receiver in a background task |

With defaults the fork's 30 s fires before the caller's 65 s, and both before the task's 120 s.

## Where each problem code is raised

Derived from: the files named in the table. Meaning and HTTP status of each code are in the
[contract map](contract.md) and `gateway-api.md`; this table says where the gateway creates it.

<!-- arch-check: gateway-codes -->
| Code | Raised in | Trigger | Side effect |
|---|---|---|---|
| `unauthorized` | `api/security.py` `require_token` | `GATEWAY_TOKEN` is set and the bearer token is missing or wrong (no token set means open) | `api/problems.py` adds `WWW-Authenticate: Bearer` |
| `device_not_found` | `services/devices.py` `DeviceCatalog.get` | id not in the list, even after one forced refresh | none |
| `invalid_request` | `api/problems.py` `register_problem_handlers` | request validation failed (bad body or `timeout_s` out of range) | none |
| `upstream_error` | `services/devices.py` `DeviceCatalog.list` (timeout); `google/error_map.py` `_timed_out`, `_named`, `_not_accepted` (Nova, Spot, aiohttp errors, other not-accepted stages); `google/login.py` `_bounded` (login step timeout) | Google answered with an error or too slowly | none |
| `auth_required` | `services/devices.py` `DeviceCatalog.list` (auth not ok); `google/error_map.py` `_auth_revoked`, `_shared_key_missing` | credentials missing, revoked or without shared key | `GoogleBackend._map` lowers the auth state to `revoked` or `incomplete` until restart; `push_channel()` becomes `None` |
| `push_unavailable` | `services/locate.py` `LocateService.locate` (not ready); `google/backend.py` `GoogleBackend.locate` (channel not started); `google/error_map.py` `map_exception`, `_not_accepted` (no receiver provider, no FCM token); `google/login.py` `_bounded` (receiver, registration) | push listener not usable | from inside the shared task, `LocateService._run` calls `report_failure` and wakes the watchdog |
| `locate_timeout` | `services/locate.py` `LocateService.locate` and `_run`; `google/backend.py` `GoogleBackend.locate` | caller deadline, shared-task deadline, or the fork ended its wait with no push seen | none; all three build it with `errors.locate_timeout` |
| `decrypt_failed` | `google/error_map.py` `_named` (fork `DecryptionError`) | reply arrived but could not be decrypted | none |
| `internal_error` | `api/problems.py` `register_problem_handlers` (catch-all); `google/error_map.py` `map_exception` (unmapped exception, missing token cache or namespace); `google/backend.py` `GoogleBackend.list_devices` (session not open) | bug or state the gateway did not expect | catch-all and unmapped exceptions are logged with their traceback |

The first matching rule of `map_exception` wins; the fork's exception classes are looked up by
name once per loaded fork.

## Public interface

- **HTTP**: the three `/v1` routes, [`gateway-api.md`](../rewrite/gateway-api.md).
- **Settings**: `GatewaySettings` in `app/settings.py` (defaults) and the env table in the
  [README](../../README.md).
- **`findhub-auth`** flags and exit codes: the host login diagram above.

## Owner notes

(none yet: add "I don't get this part" notes here.)
