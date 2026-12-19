# Findings: `findhub_gateway` (dev f28efcf, without `_vendor/`)

Refactor v2 step D. Judged against `docs/code-style.md`, the `CLAUDE.md` invariants and
`docs/rewrite/gateway-api.md` (unchanged). Map: `docs/arch/gateway.md`. Paths are relative to
`packages/gateway/src/findhub_gateway/` unless they start with `tests/` or `scripts/`.
Behaviour-pinning tests that pass unchanged through every refactor: `tests/test_api_*.py`, the
output and exit-code assertions of `tests/test_auth_cli.py`, the recorded-fixture tests in
`tests/google/` (`test_live_fixtures`, `test_*_mapping`, `test_error_mapping`).

## Summary

| id | title | kind | severity | cost |
|---|---|---|---|---|
| G-01 | Flat package; no layer subpackages or import contracts | structure | high | M |
| G-02 | `create_app` is wiring, lifespan, auth, handlers and routes in one closure | structure | high | M |
| G-03 | Objects build their own collaborators and read the whole settings | structure | medium | M |
| G-04 | `auth_cli` drives private fork code outside `google/`, copies setup, waits unbounded | structure | high | M |
| G-05 | Push-failure hook is duck-typed and travels through the error mapper | structure | medium | S |
| G-06 | `push.py` holds a port, a value, a service and a clock | module | medium | S |
| G-07 | Timeouts set in several layers, with diverging messages | module | medium | M |
| G-08 | Auth state is half live: re-read per call, sticky twice, checked in three layers | module | medium | S |
| G-09 | `errors.py` renders HTTP; `google/errors.py` is a mapper with side effects | module | medium | M |
| G-10 | `fake.py` is both the demo backend and the test fake | module | low | S |
| G-11 | Small redundancies, stale bits, `ReceiverProxy` forwarding | module | low | S |
| G-12 | Startup crashes, and waits unbounded, if the fork fails to load | bug | high | M |
| G-13 | A joining locate is cut at the first caller's deadline | bug | medium | S |
| G-14 | `channel.proxy` read outside the `try`; a stopped channel keeps a stale proxy | bug | low | S |

## Proposed target layout

19 modules, so layers (rubric §1). Settings are read only in `app/`; `services/` knows neither
FastAPI nor the fork; `google/` is the only door to `_vendor/`.

```
findhub_gateway/
  __init__.py       __version__                                <- __init__.py
  errors.py         GatewayError, titles, locate_timeout()     <- errors.py (no rendering)
  services/         use cases: no fastapi, no fork, no settings
    ports.py        Backend, PushChannel, PushSnapshot         <- backend.py, push.py
    devices.py      DeviceCatalog                              <- devices.py
    locate.py       LocateService                              <- locate.py
    watchdog.py     PushWatchdog, WatchdogTimings              <- push.py (utcnow removed)
    health.py       compose_health                             <- health.py
  google/           adapter; the only package that loads or calls the fork
    bootstrap.py session.py fcm.py mapping.py                  <- same names
    backend.py      GoogleBackend, fetch_device_rows/devices   <- google/adapter.py
    error_map.py    map_exception                              <- google/errors.py
    login.py        fork sign-in and bootstrap steps           <- auth_cli.py (fork part)
  demo.py           DemoBackend                                <- fake.py (demo part)
  api/              HTTP only; builds no services
    app.py          create_app(services, *, token), lifespan   <- api.py
    routes.py       health, devices, locate routers            <- api.py
    security.py     require_token                              <- api.py
    problems.py     problem_response, exception handlers       <- errors.py, api.py
  app/              entry points and the one wiring place
    settings.py     GatewaySettings                            <- settings.py
    wiring.py       build_services(settings, *, on_give_up)    <- api.py top, server.build_backend
    server.py       main, setup_logging, give_up               <- server.py
    auth_cli.py     argparse, output, exit codes               <- auth_cli.py (CLI part)
tests/              mirrors services/ google/ api/ app/; FakeGoogle -> tests/fakes.py
```

Each subpackage `__init__` exports its public names. Import-linter contracts:

1. **layers** (high to low): `app` > `api | google | demo` (independent) > `services` > `errors`.
   `findhub_contract` is allowed everywhere.
2. **forbidden, fork door**: nothing outside `findhub_gateway.google` imports
   `findhub_gateway.google.bootstrap`, `findhub_gateway._vendor`, `custom_components` or
   `homeassistant`. The fork is loaded with `importlib` at runtime, so grimp never sees a
   `_vendor` import; "only `google.*` imports `google.bootstrap`" is the enforceable form. Fails
   today for `auth_cli` (G-04). `scripts/` are outside the package and exempt.
3. **forbidden**: only `app` imports `findhub_gateway.app.settings`; only `api` and `app` import
   `fastapi`.
4. `app` imports `google` only through `findhub_gateway.google` (rubric §1).

## Findings

### G-01 Flat package; no layer subpackages or import contracts
- **Kind** structure · **Severity** high · **Cost** M
- **Evidence** 13 top-level modules plus `google/` (baseline gateway table); `api.py:24-30`
  imports every service module; no import-linter config. Tests flat except `tests/google/`.
- **Rubric** §1 (layers, inward imports, `__init__` exports), §7 (tests mirror), §8.
- **Change** Pure-move phase (`chore`): `git mv` into the layout above, fix imports, add
  contracts 1-4 and ruff `C901`/`PLR0913`/`PLR0915`. The splits in G-02..G-11 follow as content
  phases.
- **Behaviour impact** none. Console-script targets in `pyproject.toml` move
  (`findhub_gateway.app.server:main`, `...app.auth_cli:main`); command names stay.

### G-02 `create_app` is wiring, lifespan, auth, handlers and routes in one closure
- **Kind** structure · **Severity** high · **Cost** M
- **Evidence** `api.py:37-127` (91 lines): builds watchdog, catalog, locator (`:44-55`), lifespan
  (`:57-71`), `require_token` (`:77-84`), three handlers (`:86-100`), three routes (`:105-123`),
  all closures; the devices route does its own auth check (`:115-116`).
- **Rubric** §1 (wiring in one place), §3 FastAPI (routers, `Depends`, thin routes), §4.
- **Change** `app/wiring.py` builds the backend and a small `GatewayServices` dataclass (backend,
  watchdog, catalog, locator). `api/app.py:create_app(services, *, token)` creates `FastAPI`, puts
  `services` on `app.state`, registers `api/problems.py` handlers, includes `api/routes.py`
  routers; routes take services via `Depends` and only parse, call, return. Tests build
  `GatewayServices` from `FakeGoogle` in a fixture and keep testing over HTTP.
- **Behaviour impact** none.

### G-03 Objects build their own collaborators and read the whole settings
- **Kind** structure · **Severity** medium · **Cost** M
- **Evidence** `google/adapter.py:25-31` takes `GatewaySettings` and builds `GoogleSession`;
  `:47` builds `FcmPushChannel` inside `start`; `push.py:52,59` keeps all settings as `self._s`
  for six timings; the graph is built in `server.py:16-22` and `api.py:44-55`.
- **Rubric** §1 ("receive their collaborators … never build them or read settings").
- **Change** `GoogleBackend(session, channel)` (the channel touches the session only in `start`,
  so both can be built up front); `PushWatchdog(channel_getter, timings, *, on_give_up)` with a
  frozen `WatchdogTimings`; `build_backend` into `app/wiring.py`.
- **Behaviour impact** none.

### G-04 `auth_cli` drives private fork code outside `google/`, copies setup, waits unbounded
- **Kind** structure · **Severity** high · **Cost** M
- **Evidence** `auth_cli.py:22-24` imports `google.bootstrap`; `:84-92,109-110,132-138` call
  twelve private fork names (`_ensure_aas_token`, `_deferred_writes`, `_setup_fcm_receiver`,
  `_RUN_OPTIONS`, …), `:131` `_ENV_CLI_PROCESS`; `:30,81-83` repeat `_CONNECTION_LIMIT` and the
  `aiohttp` session of `google/session.py:15,68`; `:138` repeats `google/session.py:65`. Nothing
  in `_bootstrap` (`:79-101`) is bounded, `fetch_devices` (`:92`) included.
  `scripts/capture_fixtures.py:358-364` re-implements the request half of
  `google/adapter.py:116-123`.
- **Rubric / invariant** `CLAUDE.md` "only `google/` imports `_vendor/`" (holds by accident) and
  "no call without a timeout"; §1 (`_name` across packages), §2 (one definition).
- **Change** Fork calls move to `google/login.py` (`sign_in(...)`, `async bootstrap_login(session)
  -> list[Device]`), reusing one `new_http_session()` from `google/session.py` so the connection
  limit is defined once (the `_clear_stale_adm_token` order inside `_deferred_writes` stays).
  Bound `fetch_devices` and `_await_push_credentials` with named timeouts. Split
  `fetch_device_rows` out of `fetch_devices` for the capture script. `app/auth_cli.py` keeps
  argparse, output, exit codes.
- **Behaviour impact** none for output and exit codes; a hung device list now ends at the named
  timeout instead of hanging.

### G-05 Push-failure hook is duck-typed and travels through the error mapper
- **Kind** structure · **Severity** medium · **Cost** S
- **Evidence** `api.py:45-46` `getattr(backend, "set_push_failure_hook")`, absent from `Backend`
  (`backend.py:10-27`) and from `FakeGoogle`; `google/adapter.py:31,62-64,132`;
  `google/errors.py:28,44,48` fires it from inside the mapper;
  `tests/google/test_error_mapping.py:308-311` asserts the private `_on_push_failure`.
- **Rubric** §2 (the Protocol is the seam), §1.
- **Change** Drop the hook. `LocateService` already gets `watchdog.is_ready`; give it
  `report_failure` too (or a `PushStatus` port with both) and call it when the backend raises
  `PUSH_UNAVAILABLE`. Replace the private-attribute test with "a locate ending in
  `push_unavailable` wakes the watchdog".
- **Behaviour impact** none (`list_devices` never raises the push stages).

### G-06 `push.py` holds a port, a value, a service and a clock
- **Kind** module · **Severity** medium · **Cost** S
- **Evidence** `push.py:20-22` `utcnow` (used by `locate.py:13`), `:25-31` `PushSnapshot`, `:34-43`
  `PushChannel`, `:46-155` `PushWatchdog`; `check_once` `:94-125` has complexity 13; `:13` makes
  the port depend on settings.
- **Rubric** §4 (one responsibility, complexity 10), §1.
- **Change** Snapshot and channel to `services/ports.py` beside `Backend`; watchdog to
  `services/watchdog.py`, `check_once` split into reset-on-healthy, startup-grace and
  `_escalate(age)`; `utcnow` replaced by `partial(datetime.now, UTC)` defaults.
- **Behaviour impact** none.

### G-07 Timeouts set in several layers, with diverging messages
- **Kind** module · **Severity** medium · **Cost** M
- **Evidence** Locate: caller `locate.py:72-75`; task `:67,90-95` (first caller's deadline,
  G-13); the fork's guard (`const.LOCATION_REQUEST_TIMEOUT_S` = 30) surfaces as
  `google/adapter.py:111` with a literal "within 30 s" and the default title, while
  `locate.py:26-31` gives "No location reply within N s" plus the contract's detail; the device
  lookup at `locate.py:60` is outside `timeout_s`. Devices: `devices.py:49-55` and
  `google/adapter.py:81` both use `devices_timeout_s`; the outer always fires first, so the
  adapter's (`google/errors.py:73-74`, "upstream request timed out") is dead on the HTTP path.
  `STOP_TIMEOUT_S` twice (`api.py:34`, `google/fcm.py:14`).
- **Rubric** §4 (one named constant), §2; `backend.py:26` "the caller applies the deadline".
- **Change** Deadlines live in services: `DeviceCatalog` keeps the list timeout, the adapter
  drops its own; `LocateService` owns the locate deadline (G-13). One builder
  `errors.locate_timeout(waited_s, detail)` for both places; the adapter reads the fork's
  constant instead of the literal. One `STOP_TIMEOUT_S`.
- **Behaviour impact** `title`/`detail` text of `locate_timeout` when the fork's guard ends the
  wait (504 and `code` unchanged; no test pins the text).

### G-08 Auth state is half live: re-read per call, sticky twice, checked in three layers
- **Kind** module · **Severity** medium · **Cost** S
- **Evidence** `google/session.py:82-86` reads `secrets.json` on every call (health, devices,
  every locate, `push_channel` at `google/adapter.py:74`); sticky: `google/adapter.py:35-43,66-70`
  freezes a start-time non-ok state, `google/session.py:88-94` overrides until restart. Checks in
  the route (`api.py:115`), service (`locate.py:58`) and backend (`google/adapter.py:78,93`).
  Deleting the file turns health `down`; re-running `findhub-auth` never turns it back. Detail
  "Run findhub-auth on the host" omits the restart (README:86).
- **Rubric** §6 test (understandable without three other modules), §3 thin routes.
- **Change** Owner decision. (a, default) Read the state once in `start`, hold it in
  `GoogleBackend` with the revoke/incomplete overrides; no disk read per request. (b) Real hot
  reload, deferred in v1 (`implementation-plan.md:977`). Either way: one check in the services,
  thin route, detail "run findhub-auth, then restart the gateway".
- **Behaviour impact** (a): deleting or corrupting `secrets.json` at runtime no longer turns
  health `down`; `auth_required` detail text. (b): health returns to `ok` after re-auth.

### G-09 `errors.py` renders HTTP; `google/errors.py` is a mapper with side effects
- **Kind** module · **Severity** medium · **Cost** M
- **Evidence** `errors.py:3,31-47` FastAPI `JSONResponse` beside the exception type;
  `google/errors.py:27-81` `map_exception`: complexity 13, 55 lines, resolves fork classes per
  call (`:41,51-77`), matches a `RuntimeError` by message (`:47`), marks the session (`:58,61`),
  fires the push hook; `:36-37` handles `CancelledError`, which callers' `except Exception` never
  pass.
- **Rubric** §5 (one `errors.py` of exception types; translate once), §4.
- **Change** Rendering to `api/problems.py`. `google/errors.py` -> `google/error_map.py`: resolve
  fork classes once after `load_fork` into an ordered table `(classes, code, auth_effect)` walked
  by a short loop; return the error and let `GoogleBackend` apply the session mark. Comment the
  message match as a vendor workaround.
- **Behaviour impact** none (first-match order kept; `test_error_mapping.py` pins it).

### G-10 `fake.py` is both the demo backend and the test fake
- **Kind** module · **Severity** low · **Cost** S
- **Evidence** `fake.py:34-58` test scripting (counters, error and delay dicts) in production;
  `_walk` is a class attribute set only by `demo()` (`:55-58`); the demo reads clock and
  `random` directly (`:90-95`).
- **Rubric** §7 (fakes in tests unless production uses them), §5 (clock injected).
- **Change** `demo.py:DemoBackend` (two devices, random walk, injected clock and `Random`);
  `FakeGoogle`, `FakePushChannel` to `tests/fakes.py`.
- **Behaviour impact** none (`GATEWAY_BACKEND=fake` serves the same two devices).

### G-11 Small redundancies, stale bits, `ReceiverProxy` forwarding
- **Kind** module · **Severity** low · **Cost** S
- **Evidence** `google/mapping.py:10-15,86-89` `_STATUSES` excludes only `UNKNOWN`, which
  `ReportStatus` already yields for unknown values; `__init__.py:4-5` "Later phases add the HTTP
  API"; `google/bootstrap.py:27` repeats `settings.py:31`; `health.py:8-12` handles
  `watchdog=None`, never passed; `locate.py:53-54` `in_flight` is test-only; `google/fcm.py:86-95`
  never calls the fork's `unregister_fcm_receiver_provider`; `google/fcm.py:58-59` `__getattr__`
  hides which receiver methods the fork uses, and the per-device push-seen flag (`:48-56`) is
  correct only because `locate.py:65-70` keeps one locate per device in flight, stated nowhere.
- **Rubric** §3 (don't re-validate), §2 (wrappers), §6 (say why), §4.
- **Change** Use `ReportStatus(...)` directly; fix the docstring; make `GoogleSession` require the
  level (wiring passes the setting); drop `watchdog=None`; test behaviour instead of
  `in_flight`; unregister the provider in `stop`; name the forwarded receiver methods and the
  one-in-flight assumption in `ReceiverProxy`'s docstring.
- **Behaviour impact** none.

### G-12 Startup crashes, and waits unbounded, if the fork fails to load
- **Kind** bug · **Severity** high · **Cost** M
- **Evidence** `google/adapter.py:44` `await self._session.open()` is unguarded: `load_fork`
  raises `RuntimeError` (`google/bootstrap.py:54-58,69`); `_register_file_cache` and
  `_clear_stale_adm_token` (`google/session.py:65-66`) can raise. The lifespan (`api.py:59`)
  aborts, uvicorn exits, compose restarts in a loop with no health endpoint. `api.py:59-60` puts
  no timeout on `backend.start()` or the first `check_once()`. Only the channel start is guarded
  (`google/adapter.py:48-51`).
- **Invariant** `CLAUDE.md`: no fork exception escapes as a crash; no call without a timeout.
- **Change** Bound `backend.start()` with a named timeout. `GoogleBackend.start` logs an open
  failure and stays "not started"; the channel (built up front, G-03) reports unhealthy, and the
  watchdog's restart retries `open` + `start`, so the existing escalation ends in `give_up`.
- **Behaviour impact** yes: instead of a crashing process, health answers 503 `degraded`, then
  `down` and SIGTERM after `push_exit_after_s`; locates 503 `push_unavailable`; devices 500
  `internal_error` (not the `auth_required` the current `_open` check would give).

### G-13 A joining locate is cut at the first caller's deadline
- **Kind** bug · **Severity** medium · **Cost** S
- **Evidence** `locate.py:67` sets the shared task's deadline from whichever caller started it;
  `:90-95` raises `locate_timeout` titled with that caller's `timeout_s`. A joiner with
  `timeout_s=120` behind one with `5` gets 504 after 5 s, titled "within 5 s".
- **Contract** `gateway-api.md` Errors: `locate_timeout` = no push within (the caller's)
  `timeout_s`; Coalescing: joiners get the same result.
- **Change** Bound the shared task by one named constant (the `LocateRequest` maximum); each
  caller's own `asyncio.timeout(timeout_s)` decides its 504 with its own value; cancel the task
  when the last waiter leaves.
- **Behaviour impact** yes: a joiner with a longer `timeout_s` can get 200 where it got 504; the
  504 title always names the caller's own `timeout_s`.

### G-14 `channel.proxy` read outside the `try`; a stopped channel keeps a stale proxy
- **Kind** bug · **Severity** low · **Cost** S
- **Evidence** `google/adapter.py:95-96` reads `channel.proxy` before the `try` (`:97`); its
  `RuntimeError` (`google/fcm.py:73-74`) becomes 500 `internal_error` via `api.py:97-100` and is
  logged as unexpected by `locate.py:87-88`. `google/fcm.py:86-95` `stop` clears `_receiver` but
  not `_proxy`, so after a failed restart `proxy` returns the old proxy over a stopped receiver,
  and the fork's provider still points at it. Reachable only while the watchdog's cached
  snapshot is stale (`push_ready` gates it otherwise).
- **Invariant** `CLAUDE.md` (fork failures map to a problem code); §5.
- **Change** `stop` clears `_proxy` and unregisters the provider (G-11); `GoogleBackend.locate`
  checks for a started channel inside the mapped block and raises `PUSH_UNAVAILABLE`.
- **Behaviour impact** yes, in that race only: 503 `push_unavailable` instead of 500
  `internal_error`.

## Triage (owner, 2026-12-19)

All findings accepted. Bugs are fixed first, on today's structure. Phases in [../plan.md](../plan.md).

| id | decision | phase |
|---|---|---|
| G-01 | accepted (layout above) | R10 |
| G-02 | accepted | R11 |
| G-03 | accepted | R11 |
| G-04 | accepted | R13 |
| G-05 | accepted | R12 |
| G-06 | accepted (split lands with the move) | R10 |
| G-07 | accepted | R12 |
| G-08 | accepted, option (a): auth state read once at start, no hot reload | R04 (behaviour), R11 (one check) |
| G-09 | accepted | R11 (rendering), R12 (mapper side effects) |
| G-10 | accepted | R10 |
| G-11 | accepted | R12 |
| G-12 | accepted (bug) | R03 |
| G-13 | accepted (bug): each caller waits for its own `timeout_s` | R03 |
| G-14 | accepted (bug) | R03 |
