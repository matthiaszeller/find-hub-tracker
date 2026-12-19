# Findings: `findhub_tracker` (packages/tracker)

Refactor v2, step D. State: `dev` f28efcf. Rubric: [../../code-style.md](../../code-style.md) incl. owner
decisions. Map: [../../arch/tracker.md](../../arch/tracker.md). Paths below are relative to
`packages/tracker/src/findhub_tracker/` unless they start with `packages/` or `tests/`.

## 1. Summary

| id | title | kind | severity | cost |
|---|---|---|---|---|
| T-01 | Flat package of 12 modules; split by layer | structure | high | S (move) |
| T-02 | One concept, three shapes: make the SQLModel tables the domain objects | structure | high | M |
| T-03 | Sync `Store` with own transactions; move to `AsyncSession`, caller-owned transaction per use case | structure | high | L |
| T-04 | Wiring spread over `cli`, `TrackerService` and `notify`; settings read inside objects | structure | medium | M |
| T-05 | Engine setup: schema created on every command, Postgres branch, driver URL | module | medium | S |
| T-06 | `GatewaySource` is a pass-through wrapper; `test_source.py` tests the contract | module | medium | S |
| T-07 | Three notions of "gateway OK" | module | medium | S |
| T-08 | `service.py`: `run_cycle` complexity 15, three use cases in one class, blanket excepts | module | medium | M |
| T-09 | `notify.py` mixes domain, adapter and wiring; Protocol subclassing; `Heartbeat` is a function | module | low | S |
| T-10 | `cli.py`: sync/async mix and duplicated formatting | module | low | S |
| T-11 | One unexpected error aborts the whole cycle and loses already-decided alerts | bug | high | S |
| T-12 | Locate error policy covers 5 of 10 codes; the rest are silently dropped | bug | medium | S |
| T-13 | Failed prune is not retried for 24 h | bug | low | S |

Counts: high 4, medium 6, low 3.

## 2. Target layout

```
findhub_tracker/
  __init__.py              __version__
  errors.py                NEW: tracker exceptions (e.g. DatabaseMissing)                    §5
  domain/                  no I/O, no clock reads; may import sqlmodel (declarations) and
    __init__.py            findhub_contract *models*
    models.py              TrackedDevice, LocationFix (table=True), UtcDateTime column type,
                           from-contract constructors          <- domain.py (dataclasses, fix_from_report),
                                                                  db.py (tables, UtcDateTime),
                                                                  service.py:121 (inline Device -> DeviceInfo)
    events.py              Moved, AuthRequired, ... DomainEvent <- domain.py
    geo.py                 <- geo.py
    movement.py            movement()                           <- rules.py
    health.py              is_locatable, is_healthy, skip_reason, HealthRules, locate-error policy
                                                                <- rules.py, service.py:46 (_skip_reason), :102 (healthy)
    notifications.py       Notification, notification_for       <- notify.py
  services/
    __init__.py
    ports.py               Notifier Protocol (+ Gateway Protocol only if T-06 option b)  <- notify.py, source.py
    poll_cycle.py          PollCycle (one cycle), CycleReport   <- service.py:29-172, :225-277
    scheduler.py           run_forever, probing, _wait          <- service.py:54, :174-223
    retention.py           prune use case                       <- service.py:279 (_maybe_prune)
    clock.py               Clock alias, utcnow                  <- service.py:24
  persistence/
    __init__.py
    database.py            create_engine (aiosqlite, pragmas), create_schema, session factory <- db.py:82
    queries.py             upsert_devices, add_fixes, last_fix, history, fix_counts, prune
                           (all take AsyncSession)              <- store.py
  adapters/
    __init__.py
    log_notifier.py        LogNotifier                          <- notify.py:41
    heartbeat.py           heartbeat ping                       <- heartbeat.py
  app/
    __init__.py
    settings.py            <- settings.py
    wiring.py              builds engine, clients, rules, services <- cli.py:120, notify.py:100, service.py:85
    cli.py                 parser, logging setup, main, dispatch <- cli.py
    commands.py            status / history / export            <- cli.py:143-253
removed: source.py (T-06), store.py, db.py, notify.py, service.py, rules.py, domain.py (split as above)
tests/: mirror the tree (tests/domain, tests/services, tests/persistence, tests/adapters, tests/app)  §7
```

Import-linter contracts (land with the move phase):

- **layers** (top to bottom): `findhub_tracker.app` > `findhub_tracker.services` >
  `findhub_tracker.persistence | findhub_tracker.adapters` (independent of each other) >
  `findhub_tracker.domain`. `errors` is importable by all.
- **forbidden**: `findhub_tracker.domain` -> `httpx`, `findhub_contract.client`,
  `sqlalchemy.ext.asyncio`, `aiosqlite`, `pydantic_settings`.
- **forbidden**: `findhub_tracker.services | persistence | adapters | domain` -> `findhub_tracker.app.settings`
  (only wiring reads settings, T-04).
- **forbidden** (existing, keep): `findhub_tracker` -> `findhub_gateway`.

## 3. Findings

### T-01 Flat package of 12 modules; split by layer
- **Kind** structure · **severity** high · **cost** S (pure `git mv` + imports; content changes follow in T-02..T-10)
- **Evidence** 12 modules flat (map §2); `notify.py:1` and `cli.py:1` each span three layers; tests flat in `tests/`.
- **Rubric** §1 (subpackages by layer over ~6 modules), §7 (tests mirror the tree), §8 (import-linter).
- **Change** Move to the tree in §2 first, no logic changes; add the import-linter contracts and the
  ruff `C901`/`PLR0913`/`PLR0915` rules in the same phase (with per-line ignores for the known offenders
  `service.py:69`, `:91` until T-04/T-08 remove them).
- **Behaviour impact** none.

### T-02 One concept, three shapes: make the SQLModel tables the domain objects
- **Kind** structure · **severity** high · **cost** M
- **Evidence** contract `Device`/`LocationReport` -> frozen dataclasses `domain.py:9`, `:31` -> Core tables
  `db.py:49`, `:61`; glued by field-name matching `store.py:15-24` and `dataclasses.asdict` `store.py:47`, `:75`.
  The two contract conversions live apart (`domain.py:43` vs inline `service.py:121-131`).
  `first_seen_at` is written (`store.py:48`) but not a `DeviceInfo` field, so never read back.
- **Rubric** §2 (one concept, one definition), §3 + owner decisions (SQLModel class per table *is* the domain object).
- **Change** `domain/models.py`: `TrackedDevice` (table `devices`, incl. `first_seen_at`) and `LocationFix`
  (table `fixes`) as SQLModel `table=True` classes; `UtcDateTime` as their `sa_type`; `has_coordinates` stays a
  property. Both contract conversions become constructors next to the class
  (`LocationFix.from_report(report, *, device_id, received_at)`, `TrackedDevice.from_listing(device, *, listed_at)`).
  Delete `_FIX_FIELDS`, `_to_fix`, `asdict` glue. Name the device class so it does not shadow contract `Device`.
  Events stay frozen dataclasses (not persisted). Add a test that compares the created DDL (table, column,
  constraint and index names, nullability) against a fixture of today's schema, since there are no migrations.
- **Behaviour impact** DB schema must stay identical (existing `tracker.db` files are reused by `create_all`);
  none otherwise.

### T-03 Sync `Store` with own transactions; move to `AsyncSession`, caller-owned transaction per use case
- **Kind** structure · **severity** high · **cost** L
- **Evidence** each method opens its own `engine.begin()`/`connect()` (`store.py:44`, `:70`, `:87`, `:111`, `:123`);
  service wraps calls in `asyncio.to_thread` (`service.py:132`, `:254-258`, `:285`; `cli.py:121`); a cycle is
  1 + 2n independent transactions; `check_same_thread=False` exists only for the threads (`db.py:97`).
  `pyproject.toml` lacks `aiosqlite`.
- **Rubric** §3 (async engine + `AsyncSession`, no `to_thread`, caller owns the transaction, no method opens one).
- **Change** `Store` class -> module functions in `persistence/queries.py` taking `session: AsyncSession` first.
  Restructure the cycle as *network, then one write transaction*: gather health, device list and all locate
  outcomes first (concurrent, no DB), then `async with session_factory() as session, session.begin():` upsert
  devices, read each previous fix, add new fixes; then apply rules and notify. This keeps minute-long locate
  waits out of the SQLite write lock and avoids sharing one `AsyncSession` across concurrent tasks (not allowed).
  Prune and each CLI command are their own use case with their own transaction. Add `aiosqlite` dependency.
- **Behaviour impact** a cycle's writes become atomic: if a cycle fails after locating, none of its fixes are
  stored (today: those of devices processed before the failure are). CLI output unchanged.

### T-04 Wiring spread over `cli`, `TrackerService` and `notify`; settings read inside objects
- **Kind** structure · **severity** medium · **cost** M
- **Evidence** `TrackerService` builds `HealthRules` itself (`service.py:85-88`) and reads
  `self._settings.*` in `run_forever` (`:182-183`), `_locate_all` (`:233`), `_persist` (`:267`),
  `_maybe_prune` (`:283`); `build_notifier(settings)` (`notify.py:100`); `TrackerService.__init__` has 6
  parameters (`service.py:69`); `cli` imports `utcnow` from `service` (`cli.py:22`); object graph built
  inside `cli._run` (`cli.py:120-140`).
- **Rubric** §1 (wiring in one place; objects never build collaborators or read settings), §4 (five parameters).
- **Change** `app/wiring.py` builds engine + session factory, `GatewayClient`, heartbeat client, notifier,
  `HealthRules`, the cycle and the scheduler, passing plain values (`move_threshold_m`, `locate_concurrency`,
  `locate_timeout_s`, intervals, retention) as keyword arguments; no service holds `TrackerSettings`.
  Clock lives in `services/clock.py`. `cli` only parses, sets up logging and calls wiring/commands.
- **Behaviour impact** none.

### T-05 Engine setup: schema created on every command, Postgres branch, driver URL
- **Kind** module · **severity** medium · **cost** S
- **Evidence** `make_engine` does `mkdir` and `metadata.create_all` (`db.py:101`, `:112`) and `main` calls it
  before every command (`cli.py:264`), so `status`/`history`/`export` on a fresh machine create a directory and
  an empty DB. Postgres-only branch `store.py:38-41` (`pg_insert`, `Any` return) against an SQLite-only product
  (`compose.yaml:34`, `README.md:121`). Engine never disposed. Default URL `settings.py:17`
  (`sqlite:///data/tracker/tracker.db`) differs from compose (`sqlite:////data/tracker.db`).
- **Rubric** §3 (SQLite only, no dialect branching), §5 (`Any` only at vendored boundary), §1 (wiring decides side effects).
- **Change** `persistence/database.py`: `create_engine(url) -> AsyncEngine` (aiosqlite, WAL + FK pragmas,
  `StaticPool` for `:memory:`), separate `create_schema(engine)`; only `run` creates directory and schema.
  Read-only commands fail with a clear message if the DB file is missing. Use `sqlite.insert` only; delete
  `_insert`. Settings validate the URL: accept `sqlite://` (rewrite to `sqlite+aiosqlite://`), reject other
  schemes. `await engine.dispose()` on exit.
- **Behaviour impact** CLI: read-only commands on a missing DB print an error and exit non-zero instead of
  creating an empty DB; non-SQLite `DATABASE_URL` fails at startup.

### T-06 `GatewaySource` is a pass-through wrapper; `test_source.py` tests the contract
- **Kind** module · **severity** medium · **cost** S
- **Evidence** `source.py:24-41`: three forwarding methods, the only addition is `timeout_s` on `locate`
  (`:39-41`); it subclasses its Protocol (`source.py:24`); `tests/test_source.py` drives a `GatewayClient`
  over `httpx.MockTransport` and asserts contract behaviour (problem mapping, transport error -> unreachable).
- **Rubric** §2 (no pass-through wrapper; Protocol only for two real implementations or a seam the real
  class cannot give; never subclass a Protocol), §7 (test through the layer's own interface).
- **Change** Delete `source.py`. The cycle takes the `GatewayClient` and the locate timeout itself
  (`client.locate(device_id, timeout_s=self._locate_timeout_s)`). Option (a, preferred by the rubric): tests
  build a real `GatewayClient` on a `MockTransport` driven by a scripted fake gateway in `tests/` (also
  exercises wire parsing). Option (b): keep a structural `Gateway` Protocol in `services/ports.py`, documented as
  a test seam for `FakeSource`. Owner picks. Move the contract assertions of `test_source.py` to the contract
  tests (contract reviewer). Cross-package note for the contract reviewer: a client-level default locate
  timeout would make even the keyword argument unnecessary.
- **Behaviour impact** none.

### T-07 Three notions of "gateway OK"
- **Kind** module · **severity** medium · **cost** S
- **Evidence** `healthy` inline (`service.py:102-106`, then `False` on device-list error `:116`) drives the
  heartbeat; `locatable()` (`rules.py:76`) treats `unknown` as locatable and drives skipping; `HealthRules.should_locate()`
  (`rules.py:212`) and the `_unhealthy_now` flag that feeds it (`rules.py:130`, `:148`, `:158`) are used only by
  tests (`tests/test_rules_health.py:43` etc.). `_skip_reason` (`service.py:46`) is a third copy of the decision.
- **Rubric** §2 (one concept, one definition), §4 (boolean names as questions), §6 (a reader should not need three modules).
- **Change** `domain/health.py` holds `is_locatable(health)`, `is_healthy(health)` and `skip_reason(health)`
  side by side, with one docstring that says why `unknown` is locatable but not healthy. Delete `should_locate`
  and `_unhealthy_now`; adjust those rule tests.
- **Behaviour impact** none.

### T-08 `service.py`: `run_cycle` complexity 15, three use cases in one class, blanket excepts
- **Kind** module · **severity** medium · **cost** M (mostly done together with T-03)
- **Evidence** `run_cycle` `service.py:91-172` (82 lines, C 15): gate, list, convert, upsert, locate, per-device
  branch, notify, heartbeat, three-way log line. The class also holds the scheduler (`:174-223`) and pruning
  (`:279-289`). `except Exception` outside the outermost loop: `_probe_until` (`:218`, logs at DEBUG, hides
  programming errors), `_notify` (`:276`), `_maybe_prune` (`:286`). No `errors.py`. `CycleReport` counters are
  read only by tests; the loop reads `.skipped` (`:189`).
- **Rubric** §4 (40 lines, C 10, one responsibility per module), §5 (`errors.py`; catch once, blanket only outermost).
- **Change** Split into `services/poll_cycle.py`, `scheduler.py`, `retention.py` (§2 layout). Inside the cycle:
  `_check_gateway()` -> health, devices or error; `_locate_all()`; `_record()` (T-03 transaction); a pure domain
  function that turns outcomes + previous fixes into events; `_report()` builds `CycleReport` and logs from it.
  Probe catches `GatewayError` only; notifier and prune failures are caught as the adapter's declared error
  type (or logged at the one outermost handler).
- **Behaviour impact** none intended; log line texts are pinned by `tests/test_service.py:267`, `:342`, keep them.

### T-09 `notify.py` mixes domain, adapter and wiring; Protocol subclassing; `Heartbeat` is a function
- **Kind** module · **severity** low · **cost** S
- **Evidence** `notify.py` holds `Notification` + `notification_for` (domain mapping, `:22`, `:50`), the
  `Notifier` Protocol (`:33`), `LogNotifier` subclassing it (`:41`) and `build_notifier` reading settings
  (`:100`); a module-level logger name typed by hand (`notify.py:19`, `heartbeat.py:7`). `Heartbeat`
  (`heartbeat.py:10`) is `__init__` + one method, timeout as a default literal (`:13`).
- **Rubric** §1, §2 (no Protocol subclassing; class with one method is a function), §4 (tuning constants).
- **Change** Split per layout. `LogNotifier` satisfies `Notifier` by shape; the Protocol's docstring names its
  seam (`RecordingNotifier`/failing notifier in tests, which `LogNotifier` cannot simulate). Heartbeat becomes
  `async def ping_heartbeat(client, url, *, ok, timeout_s)` bound in wiring (or keeps the class if it gains
  state); timeout from settings or a named constant. Loggers via `__name__`.
- **Behaviour impact** none (logger names stay the same if modules keep their dotted names; otherwise log
  record `name` changes).

### T-10 `cli.py`: sync/async mix and duplicated formatting
- **Kind** module · **severity** low · **cost** S
- **Evidence** `_status` is sync but runs `asyncio.run(_gateway_line(...))` mid-function (`cli.py:159`); the
  "where/accuracy" formatting is duplicated (`cli.py:171-174`, `:223-226`); 271 lines mixing parser, logging
  setup, wiring and three commands; `_resolve` both looks up and writes to stderr (`:182-195`).
- **Rubric** §4 (one responsibility, ~250 lines), §1.
- **Change** `app/cli.py` (parser, logging, dispatch: one `asyncio.run` per command) and `app/commands.py`
  (async `status`/`history`/`export` over one session each, a shared `_describe_fix` formatter; `_resolve`
  returns a result and the caller prints).
- **Behaviour impact** none; CLI output is pinned by `tests/test_cli.py`.

## 4. Bugs

### T-11 One unexpected error aborts the whole cycle and loses already-decided alerts
- **Kind** bug · **severity** high · **cost** S
- **Evidence** `_locate_all` catches only `GatewayError` per task (`service.py:238-242`); any other exception
  cancels the `TaskGroup` (`:244`) and so every other device's locate. Reachable today: `LOCATE_TIMEOUT_S`
  has no bounds (`settings.py:20`) but the client raises `pydantic.ValidationError` outside 5..120
  (`packages/contract/src/findhub_contract/client.py:136`), so every cycle fails. A DB error in `_persist`
  (`service.py:258`) aborts the remaining devices the same way. Worse, `on_cycle_health` (`:117`) and
  `on_locate_ok/error` (`:138`, `:143`) have already moved the `HealthRules` state, but `_notify` (`:147`) is
  never reached: an `AuthRestored`, `GatewayRecovered` or `LocateRecovered` edge is lost for good.
- **Rubric** gateway-api contract ("skip this device this cycle"); §5 (catch where handled).
- **Change** Bound `locate_timeout_s` in settings (`Field(ge=5, le=120)`). Isolate devices: a per-device
  unexpected error becomes that device's failure outcome (logged with traceback, counted like `internal_error`).
  Send the events decided so far even if a later step of the cycle fails (notify in a `finally`, or apply rule
  transitions only after the write succeeded, per T-03 ordering). Test: one device raising `RuntimeError`
  does not stop the other, and a recovery event is still notified.
- **Behaviour impact** notifications: recovery/alert edges no longer lost; other devices still located;
  `CycleReport.failed` counts the device; misconfigured `LOCATE_TIMEOUT_S` fails at startup.

### T-12 Locate error policy covers 5 of 10 codes; the rest are silently dropped
- **Kind** bug · **severity** medium · **cost** S
- **Evidence** `rules.py:22-31` counts `locate_timeout`, `upstream_error`, `internal_error`, `unreachable` and
  alerts on `decrypt_failed`; `on_locate_error` returns early for everything else (`rules.py:193`), neither
  counting nor resetting. Pinned as intended for three codes by `tests/test_rules_health.py:134`. Not covered:
  `device_not_found` (gateway-api.md: "refresh the device list"; the tracker never calls
  `devices(refresh=True)`, so a device gone from the account but still in the gateway's cache fails silently
  forever), `unauthorized` (gateway-api.md: "alert"), `invalid_request`, and any unknown future code (the client
  returns a plain `GatewayError` for it).
- **Rubric** §6 test (a reader cannot see from the code which codes are deliberately ignored); gateway-api.md table.
- **Change** An explicit, exhaustive mapping `ProblemCode -> policy` in `domain/health.py` (count / alert now /
  skip-cycle), with unknown codes counted; `device_not_found` counts and requests `refresh=True` on the next
  listing. Owner confirms the table, then the parametrised test pins all codes.
- **Behaviour impact** notifications: `LocateFailing` for devices failing with `device_not_found`,
  `unauthorized`, `invalid_request` or unknown codes; device listing occasionally with `refresh=true`.

### T-13 Failed prune is not retried for 24 h
- **Kind** bug · **severity** low · **cost** S
- **Evidence** `_last_prune = at` is set before the attempt (`service.py:282`); a failure (`:286`) waits a
  full `_PRUNE_EVERY`. Prune timing also resets on restart (in-memory, map §7.7), so a tracker restarted more
  often than daily prunes on every start, which is harmless.
- **Rubric** §5 (handle the error where it is caught).
- **Change** Set the timestamp only after success, in `services/retention.py`.
- **Behaviour impact** a failed prune is retried next cycle (log lines only).

## Triage (owner, 2026-12-19)

All findings accepted. Bugs are fixed first, on today's structure. Phases in [../plan.md](../plan.md).

| id | decision | phase |
|---|---|---|
| T-01 | accepted (layout in §2) | R06 |
| T-02 | accepted; schema must stay identical (snapshot from R01) | R07 |
| T-03 | accepted (async engine, caller-owned transaction) | R07 |
| T-04 | accepted | R09 |
| T-05 | accepted, incl. read-only commands failing on a missing database | R07 |
| T-06 | accepted, option (a): delete `source.py`, no Protocol seam | R05 |
| T-07 | accepted | R08 |
| T-08 | accepted | R08 |
| T-09 | accepted | R09 |
| T-10 | accepted | R09 |
| T-11 | accepted (bug) | R02 |
| T-12 | accepted (bug): every code has an explicit policy, unknown codes count, `device_not_found` also refreshes the device list | R02 |
| T-13 | accepted (bug) | R02 |
