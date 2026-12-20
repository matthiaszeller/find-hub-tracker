# Map: `findhub_gateway` (dev 3723424, without `_vendor/`)

The gateway is the only process that talks to Google Find Hub: it serves the `/v1` HTTP
contract of `docs/rewrite/gateway-api.md` (health, device list, locate) on top of the vendored
GoogleFindMy-HA fork. It also ships `findhub-auth`, a host-only CLI that runs the fork's
browser login and writes `secrets.json`.

Size: 19 modules, ~1230 source lines, ~2350 test lines (`docs/refactor/baseline.md`). Flat
package plus one subpackage `google/`; no layer folders.

## Modules

| Module | Responsibility today | Key public names | Rubric layer it acts as |
|---|---|---|---|
| `server` | Process entry: settings, logging, backend choice, uvicorn | `main`, `build_backend`, `give_up`, `setup_logging` | app (wiring) |
| `settings` | Env-driven config, no prefix | `GatewaySettings` | app |
| `api` | Builds watchdog, catalog and locator, lifespan, token check, problem handlers, three routes, all inside one function | `create_app` | app (routes **and** wiring) |
| `auth_cli` | `findhub-auth`: parses arguments, prints, returns exit codes; the fork steps are in `google.login` | `run`, `main`, `EXIT_*` | app (CLI) |
| `backend` | `Protocol` of what the API needs from Google | `Backend` | services (port) |
| `devices` | Device list cache, TTL, single-flight refresh, list timeout | `DeviceCatalog` | services |
| `locate` | Coalescing per device, concurrency cap, deadlines, result normalising | `LocateService` | services |
| `push` | `PushChannel` protocol, `PushSnapshot`, the escalating `PushWatchdog`, and `utcnow` | `PushChannel`, `PushSnapshot`, `PushWatchdog`, `utcnow` | services + port |
| `health` | Builds the `/v1/health` body from auth state and watchdog | `compose_health` | services (pure) |
| `errors` | `GatewayError` (one problem code) and its RFC 9457 `JSONResponse` | `GatewayError`, `problem_response` | domain error + app rendering |
| `fake` | Scriptable in-memory backend; also the `GATEWAY_BACKEND=fake` demo | `FakeGoogle`, `FakePushChannel` | adapter (prod + tests) |
| `google.bootstrap` | Loads fork `main.py` as virtual package `custom_components.googlefindmy`, sets env | `load_fork`, `fork_module`, `VENDOR_DIR` | adapter (vendor loader) |
| `google.session` | Token-cache + aiohttp session lifetime; reads auth state from the file | `GoogleSession`, `read_auth_state` | adapter |
| `google.fcm` | Fork FCM receiver as a `PushChannel`; proxy that records pushes per device | `FcmPushChannel`, `ReceiverProxy` | adapter |
| `google.adapter` | `GoogleBackend` (implements `Backend`) and `fetch_devices` | `GoogleBackend`, `fetch_devices` | adapter |
| `google.errors` | Fork exception -> `GatewayError`, with side effects | `map_exception` | adapter |
| `google.mapping` | Pure: fork row dicts -> contract `Device` / `LocationReport` | `device_from_row`, `report_from_row`, `type_name` | adapter (pure) |

Outside `src/`: `scripts/sync_fork.py` (copies and verifies `_vendor/`) and
`scripts/capture_fixtures.py` (records anonymized fixtures); both import `google.*`.

## Dependencies

Internal graph (simplified from baseline section 2; no cycles):

```mermaid
flowchart LR
    server --> api & fake & gadapter[google.adapter] & settings
    api --> devices & locate & push & health & errors & backend & settings
    locate --> devices & backend & push & errors
    devices --> backend & errors
    backend --> push
    health --> push
    push --> settings
    fake --> push & errors
    auth_cli --> gadapter & gboot[google.bootstrap] & gsession[google.session]
    gadapter --> gerrors[google.errors] & gfcm[google.fcm] & gmapping[google.mapping] & gsession & gboot & push & errors & settings
    gerrors --> gsession & gboot & errors
    gfcm --> gsession & gboot & push
    gsession --> gboot
```

Every module except `settings`, `server`, `google.bootstrap`, `google.fcm` and the `__init__`s imports
`findhub_contract` (models, `ProblemCode`, `PROBLEM_STATUS`).

**Seam to `_vendor/`.** No module has a static `import` of `_vendor`. `google.bootstrap`
execs `_vendor/gfmy/main.py`; everything else is fetched at call time with
`fork_module("<dotted>")` or as attributes of the loaded `main` module:

| From | Fork module / attribute |
|---|---|
| `google.adapter` | `NovaApi.ExecuteAction.LocateTracker.location_request` (`get_location_data_for_device`), `NovaApi.ListDevices.nbe_list_devices`, `ProtoDecoders.decoder`, `ProtoDecoders.DeviceUpdate_pb2` |
| `google.fcm` | `main._setup_fcm_receiver`; `location_request.register_fcm_receiver_provider` |
| `google.session` | `main._register_file_cache`, `main._clear_stale_adm_token` |
| `google.errors` | exception classes from `location_request`, `NovaApi.nova_request`, `SpotApi.spot_request`, `Auth.token_retrieval`, `...LocateTracker.decrypt_locations`, `SpotApi.GetEidInfoForE2eeDevices.get_eid_info_request`, `exceptions`; plus the stubbed `homeassistant.exceptions` |
| `google.login` (called by `auth_cli`) | `main._ensure_authenticated`, `_clear_stale_tokens_for_reauth`, `_ensure_aas_token`, `_deferred_writes`, `_ensure_vault_keys`, `_clear_stale_adm_token`, `_setup_fcm_receiver`, `_await_push_credentials`, `_register_file_cache`, `_configure_cli_logging`, `_RUN_OPTIONS`/`_RunOptions`; `KeyBackup.shared_key_retrieval._ENV_CLI_PROCESS` |

Third-party: `fastapi` (`api`, `errors`), `uvicorn` (`server`), `pydantic`/`pydantic_settings`
(`settings`), `aiohttp` (`google.session`, `google.errors`). The vendored closure
pulls `cryptography`, `gpsoauth`, `protobuf`, `grpclib`, etc. Extra `auth` (host only):
`selenium`, `undetected-chromedriver`, `setuptools`.

## Public interface

- **HTTP** (`api.create_app`): `GET /v1/health` (public; 200 if ok, else 503),
  `GET /v1/devices?refresh=` and `POST /v1/devices/{device_id}/locate` (body
  `LocateRequest{timeout_s}`, optional), both behind `require_token` when `GATEWAY_TOKEN` is set.
  Errors are `application/problem+json` via handlers for `GatewayError`,
  `RequestValidationError` (-> `invalid_request`) and any `Exception` (-> `internal_error`).
- **CLI**: `findhub-gateway` -> `server:main`; `findhub-auth` -> `auth_cli:main`
  (`--out` required, `--reauth`, `--debug`, `--no-account-check`, `--check`; exit 0 ok,
  1 missing `auth` extra, 2 credentials not ok, 4 a login step timed out; fork `SystemExit` codes pass through).
- **Settings** (`GatewaySettings`, env names = upper-case field): `SECRETS_PATH`,
  `GATEWAY_HOST`, `GATEWAY_PORT`, `GATEWAY_TOKEN`, `GATEWAY_BACKEND` (`google`|`fake`),
  `MAX_CONCURRENT_LOCATES`, `DEVICE_CACHE_TTL_S`, `DEVICES_TIMEOUT_S`, `PUSH_CHECK_INTERVAL_S`,
  `PUSH_STARTUP_GRACE_S`, `PUSH_NUDGE_AFTER_S`, `PUSH_RESTART_AFTER_S`,
  `PUSH_RESTART_TIMEOUT_S`, `PUSH_RESTART_BACKOFF_MAX_S`, `PUSH_EXIT_AFTER_S`, `LOG_LEVEL`,
  `FORK_LOG_LEVEL`.
- **Backend protocol** (`backend.Backend`), implemented by `FakeGoogle` and `GoogleBackend`:
  `start()`, `stop()`, `auth_state()`, `push_channel() -> PushChannel | None`,
  `list_devices()`, `locate(device_id, name)`. `GoogleBackend` also has
  `set_push_failure_hook`, which is not part of the protocol. `PushChannel` (`snapshot`,
  `nudge`, `restart`) is implemented by `FakePushChannel` and `FcmPushChannel`.

## Main flows

**(a) Startup.** `server.main` -> `GatewaySettings()` -> `setup_logging` -> `build_backend`
(`fake`: `FakeGoogle.demo()`; `google`: lazy import, `GoogleBackend(settings)`, which builds a
`GoogleSession` but loads nothing) -> `create_app(settings, backend, on_give_up=give_up)`:
builds `PushWatchdog(backend.push_channel, settings)`, wires `watchdog.report_failure` into the
backend if it has `set_push_failure_hook`, builds `DeviceCatalog` and `LocateService`
(`push_ready=watchdog.is_ready`). `uvicorn.run`. In the lifespan: `backend.start()` ->
`GoogleBackend.start`: `read_auth_state(secrets_path)`; not ok -> remember the state and stay
closed; ok -> `GoogleSession.open` (`load_fork`, `_register_file_cache("")`,
`_clear_stale_adm_token`, aiohttp session) -> `FcmPushChannel.start` (`_setup_fcm_receiver`,
wrap in `ReceiverProxy`, `register_fcm_receiver_provider`; failure only logged). Then
`watchdog.check_once()` and the `watchdog.run()` task. Shutdown: cancel the task,
`backend.stop()` bounded by `STOP_TIMEOUT_S` (10 s).

**(b) GET devices.** Route checks `backend.auth_state()` (else `auth_required`) ->
`DeviceCatalog.list(refresh)`: fresh within `ttl_s` -> copy; else lock + generation counter
so waiters reuse one fetch; `asyncio.timeout(devices_timeout_s)` (timeout -> `upstream_error`)
-> `GoogleBackend.list_devices` (own `asyncio.timeout(devices_timeout_s)`) -> `fetch_devices`
(`async_request_device_list` -> `parse_device_list_protobuf` -> `get_devices_with_location`
-> `device_from_row` + `type_name`). Any exception -> `map_exception`.

**(c) Locate.** Route -> `LocateService.locate(device_id, timeout_s)`: auth check ->
`DeviceCatalog.get` (miss forces one refresh, then `device_not_found`) -> `push_ready()` (the
watchdog's last snapshot; else `push_unavailable`) -> join or create the in-flight task for
the device: `_run` holds `asyncio.timeout_at(deadline)` of the first caller plus the semaphore
(`max_concurrent_locates`; queue time counts) -> `GoogleBackend.locate`: `proxy.begin(id)`,
fork `get_location_data_for_device(...)` (sends Nova request, waits for the FCM push through
the proxy-wrapped callback, decrypts) -> `report_from_row` per row. Empty rows: push seen ->
`[]`, else `locate_timeout`. Exceptions -> `map_exception` (first match wins; push stages ->
`push_unavailable` and calls the hook, which wakes the watchdog; auth errors ->
`session.mark_revoked`/`mark_incomplete` + `auth_required`; decrypt -> `decrypt_failed`;
Nova/Spot/aiohttp/timeout -> `upstream_error`; rest logged -> `internal_error`). Each caller
waits on `asyncio.shield(task)` under its own `asyncio.timeout(timeout_s)` -> `locate_timeout`.
`_finished` drops the task and logs non-`GatewayError` failures; `_normalise` dedupes and sorts
newest first into `LocateResult`.

**(d) Health and watchdog.** `GET /v1/health` -> `compose_health(auth_state, watchdog,
version)`: auth not ok -> `down`; else `watchdog.status()` (`ok` if last snapshot healthy,
`degraded` otherwise, `down` after giving up) and `push_health()`. `PushWatchdog.run` calls
`check_once` every `push_check_interval_s` or earlier on `report_failure`. `check_once`:
healthy resets everything; unhealthy: grace (`push_startup_grace_s`) until first healthy,
`nudge()` after `push_nudge_after_s`, `_restart` (bounded, backoff 30 s doubling to
`push_restart_backoff_max_s`) after `push_restart_after_s` or when the supervisor is not
running, and after `push_exit_after_s` calls `on_give_up` = `server.give_up` (SIGTERM to
itself, so compose's `restart: unless-stopped` restarts the container).

**(e) Host auth.** `auth_cli.main` -> `run`: `--check` -> `read_auth_state` and exit.
Otherwise `_missing_browser_extra` -> `google.login.prepare_fork` (load the fork, set its
env/logging/run options) -> `sign_in` (optional `_clear_stale_tokens_for_reauth` with restore on
failure, then `_ensure_authenticated`, the browser) -> `asyncio.run(finish_login)` (register the
cache, AAS token, vault keys, FCM receiver and push credentials inside `_deferred_writes`, then
the device list; each await has a named timeout except the person-bound vault keys, and a
timeout ends as exit 4) -> print the device names -> `read_auth_state` and exit code.

## Surprising or hard to follow

1. **`create_app` is the wiring and the router.** 91 lines; builds every service, defines
   the lifespan, token dependency, three handlers and three routes as closures. There is no
   other place where the object graph is assembled.
2. **Locate has three timeouts**: each caller's `timeout_s`, the task's `timeout_at` set by
   the *first* caller (a joiner with a longer `timeout_s` is still cut at the first deadline),
   and the fork's own ~30 s guard, which returns empty rows; the adapter then raises
   `locate_timeout` with a literal "within 30 s". The device list has two timeouts from the same
   setting (catalog and adapter) whose `upstream_error` details differ.
3. **Push failure hook is duck-typed**: `create_app` uses `getattr(backend,
   "set_push_failure_hook")`; the hook is not on `Backend`, so `FakeGoogle` silently lacks it.
4. **`push.py` holds four things**: the protocol, the snapshot, the watchdog, and `utcnow`,
   which `locate.py` imports from there. `PushWatchdog` takes the whole `GatewaySettings`, so
   the protocol module depends on settings.
5. **`auth_cli` drives a dozen private fork functions** through the module `load_fork`
   returns. It sits outside `google/` (the import rule holds only because nothing imports
   `_vendor` by name), re-creates the session setup instead of using `GoogleSession`
   (`_CONNECTION_LIMIT = 16` exists in both), and does not pass a fork log level.
6. **Fork is process-global**: `load_fork` sets `GOOGLEFINDMY_SECRETS_PATH`, registers a
   virtual package in `sys.modules` with `homeassistant` stubs; `register_fcm_receiver_provider`
   installs a global. Fork classes in `map_exception` are looked up per call, so it works only
   after `load_fork`.
7. **Auth state is re-read from disk on every call** (`read_auth_state` in
   `GoogleSession.auth_state`; health, devices, locate and `push_channel` each call it), but
   two overrides are sticky: a start-time non-ok state freezes in `GoogleBackend`, and
   `mark_revoked`/`mark_incomplete` last until restart. No hot reload after `findhub-auth`.
8. **Startup can still crash**: only `FcmPushChannel.start` is guarded in `GoogleBackend.start`;
   an error in `GoogleSession.open` (`load_fork`, `_clear_stale_adm_token`) aborts the
   lifespan. `channel.proxy` in `GoogleBackend.locate` is read outside the `try`, so its
   `RuntimeError` reaches the generic `internal_error` handler, not `map_exception`.
9. **`ReceiverProxy` forwards everything via `__getattr__`** and uses a thread lock; its
   per-device "push seen" flag is correct only because `LocateService` allows one locate per
   device at a time.
10. **`fake.py` is production code** (demo backend) and the test fake; `_walk` is a class
    attribute set only by `demo()`, and the demo reads the clock directly.
11. **`errors.py` mixes** the exception type with FastAPI response rendering;
    `google/errors.py` is not an errors module but the exception mapper (complexity 13,
    55 lines). `report_from_row` filters to `_STATUSES` although `ReportStatus` already parses
    unknown values to `unknown`.
12. **Small stale bits**: `__init__` docstring says "later phases add the HTTP API";
    `FORK_LOG_LEVEL` default duplicates the settings default; `compose_health` accepts
    `watchdog=None`, which no caller passes; `LocateService.in_flight` is used only by tests.
    Tests are flat except `tests/google/`, so they do not mirror a layer tree.

## Owner notes

