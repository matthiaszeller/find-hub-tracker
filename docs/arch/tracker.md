# Map: `findhub_tracker` (packages/tracker)

Checked against `c1ccf39`. Numbers and import graph: `make stats`. Judgement and history:
`docs/refactor/`. Overview of all packages: [overview.md](overview.md); the HTTP client the
tracker uses and its timeouts: [contract.md](contract.md).

## Purpose

The tracker polls the gateway on a fixed schedule (over HTTP, through `findhub_contract`),
stores every location fix in SQLite, and turns movement and health changes into notifications
and a heartbeat ping. It also offers read-only CLI views (`status`, `history`, `export`) of that
history. It never imports `findhub_gateway` (GPL boundary, enforced by import-linter and ruff).

## Layers and modules

Layers follow `packages/tracker/.importlinter`: a layer may import only from layers below it,
and `persistence` and `adapters` do not import each other. Only `app` reads settings
(`app.settings`). The `domain` imports no I/O library (`httpx`, `aiosqlite`, `pydantic_settings`,
and in `domain/ruff.toml` also the async engine and `GatewayClient`). `errors` is the lowest
layer: it holds the exceptions every layer may raise or catch and imports none of them. Each subpackage exports its public
names from its `__init__`.

Derived from: `packages/tracker/.importlinter`, `packages/tracker/ruff.toml`,
`src/findhub_tracker/domain/ruff.toml`, the tree under `src/findhub_tracker/`.

```mermaid
%% arch-check: tracker-layers
flowchart TB
    subgraph app["app"]
        app_cli["app.cli<br/>argparse entry point"]
        app_commands["app.commands<br/>status, history, export"]
        app_wiring["app.wiring<br/>builds and runs the tracker"]
        app_settings["app.settings<br/>env configuration"]
    end
    subgraph services["services"]
        services_poll_cycle["services.poll_cycle<br/>PollCycle"]
        services_scheduler["services.scheduler<br/>Scheduler"]
        services_retention["services.retention<br/>Retention"]
        services_cycle_report["services.cycle_report<br/>CycleReport, CycleRun"]
        services_ports["services.ports<br/>Notifier port"]
        services_clock["services.clock<br/>utcnow"]
    end
    subgraph persistence["persistence"]
        persistence_database["persistence.database<br/>engine, sessions"]
        persistence_queries["persistence.queries<br/>one function per query"]
    end
    subgraph adapters["adapters"]
        adapters_heartbeat["adapters.heartbeat<br/>Heartbeat"]
        adapters_log_notifier["adapters.log_notifier<br/>LogNotifier"]
    end
    subgraph domain["domain"]
        domain_models["domain.models<br/>TrackedDevice, LocationFix"]
        domain_events["domain.events<br/>DomainEvent"]
        domain_health["domain.health<br/>HealthRules, LOCATE_POLICY"]
        domain_movement["domain.movement<br/>detect_movement"]
        domain_notifications["domain.notifications<br/>notification_for"]
        domain_geo["domain.geo<br/>haversine_m"]
    end
    subgraph errors["errors"]
        errors_module["errors<br/>TrackerError, NotificationFailed"]
    end
    ext_contract["findhub_contract<br/>external, HTTP client and wire models"]
    ext_io["httpx, aiosqlite, pydantic_settings<br/>external, not for domain"]
    ext_gateway["findhub_gateway<br/>external, forbidden"]

    app -->|"wiring builds everything"| services
    app -->|"read-only CLI calls queries directly"| persistence
    app -->|"Heartbeat, LogNotifier"| adapters
    app -->|"models, HealthRules"| domain
    app -->|"GatewayClient, settings bounds"| ext_contract
    services -->|"queries, SessionFactory"| persistence
    services -->|"Heartbeat, concrete, no port"| adapters
    services -->|"rules, events, models"| domain
    persistence -->|"tables are the models"| domain
    adapters -->|"Notification"| domain
    domain -->|"Device, LocationReport, Health, ProblemCode"| ext_contract
    services -->|"GatewayClient"| ext_contract
    domain -.->|"forbidden"| ext_io
    services -.->|"forbidden: app.settings"| app
    domain -.->|"forbidden"| ext_gateway
```

Not drawn: module-to-module imports (`make stats` lists them), `__init__` modules (they only
re-export), and tests (they mirror the tree). `errors` is used by `app.cli`,
`persistence.database` and `services.poll_cycle`; no arrow is drawn to it.

| module | responsibility | key public names |
|---|---|---|
| `app.cli` | argparse entry point; logging setup; routes `run` to wiring and the other commands to a read-only session | `main` |
| `app.commands` | `status`, `history`, `export` over an existing database | `status`, `history`, `export` |
| `app.wiring` | builds the gateway client, notifier, rules, cycle and scheduler; signal handling; engine lifetime | `run_tracker`, `build_gateway_client`, `build_notifier` |
| `app.settings` | env-var configuration | `TrackerSettings` |
| `services.poll_cycle` | one cycle: gateway check, locates, one write transaction, rules, notify, prune, heartbeat | `PollCycle` |
| `services.scheduler` | fixed-rate loop with early health probing after a skipped cycle | `Scheduler` |
| `services.retention` | deletes old fixes, at most once per 24 h | `Retention` |
| `services.cycle_report` | what a cycle found, its report and log line | `CycleRun`, `CycleReport` |
| `services.ports` | what services need from outside | `Notifier` |
| `services.clock` | the clock services read | `utcnow` |
| `persistence.database` | async SQLite engine (WAL, foreign keys), schema creation, session factory, opening an existing database | `create_engine`, `create_schema`, `create_session_factory`, `open_existing`, `SessionFactory` |
| `persistence.queries` | upsert devices, save and read fixes, prune; the caller owns the transaction | `upsert_devices`, `save_fixes`, `find_last_fix`, `list_fixes`, `list_devices`, `count_fixes`, `prune_fixes` |
| `adapters.heartbeat` | Healthchecks-style GET ping, errors logged only | `Heartbeat` |
| `adapters.log_notifier` | logs each notification | `LogNotifier` |
| `domain.models` | the two tables as SQLModel classes; contract-to-row conversions | `TrackedDevice`, `LocationFix` |
| `domain.events` | the seven domain events | `DomainEvent`, `Moved`, `GatewayDown`, ... |
| `domain.health` | in-memory alert state machine, locate-error policy table, health predicates | `HealthRules`, `LOCATE_POLICY`, `is_locatable`, `is_healthy` |
| `domain.movement` | movement between two fixes | `detect_movement` |
| `domain.notifications` | event to message mapping and priority | `Notification`, `notification_for` |
| `domain.geo` | great-circle distance | `haversine_m` |

## Transactions and health, in prose

- **Network first, then one write.** A cycle makes all its HTTP calls (health, devices, every
  locate) before it touches the database. `PollCycle._save` then upserts the devices, reads
  the previous fix with coordinates and saves the new fixes in one transaction. The previous
  fix is read before the new ones are stored; that is what `detect_movement` compares against.
- **A database failure stores nothing.** On `SQLAlchemyError` the transaction is rolled back,
  located devices count as failed in the report and the cycle is unhealthy, but the rules see
  nothing: it is not a locate failure.
- **Alerts are not lost.** Events decided in the cycle are sent in a `finally`, also on an
  unexpected exception or cancellation. Prune and heartbeat run only after a cycle that
  returned; if anything unexpected escapes, `Scheduler` logs it and pings `ok=False`.
- **Prune is its own transaction**, in `Retention`, at most once per 24 h; the time is set only
  after a success, so a failure is retried next cycle.
- **Skipped versus unhealthy.** A cycle is skipped when the gateway is not locatable (no health
  answer, auth not ok, status `down` or `degraded`). `unknown` status is locatable but not
  healthy: it is located, and the heartbeat is pinged as failed. A skipped cycle makes
  `Scheduler` probe `GET /v1/health` every `retry_interval_s` until locatable, then run a cycle
  at once. A failed device listing is not skipped: it stays on schedule. Probes never feed the
  rules, the notifier or the heartbeat.
- **Locate errors** follow `LOCATE_POLICY` in `domain.health` (the table lives there; the
  codes are owned by [contract.md](contract.md)). One device's unexpected exception becomes a
  `tracker_error` for that device only; the others continue. `device_not_found` also makes the
  next device listing ask for a refresh.
- **Rule state is in memory.** After a restart an alert can fire once more.

## One poll cycle

Derived from: `services/poll_cycle.py` (`PollCycle.run`), `services/scheduler.py`,
`services/retention.py`, `services/cycle_report.py`, `persistence/queries.py`. The routes are
under the gateway's `/v1` prefix; what happens behind them is in [gateway.md](gateway.md).

```mermaid
%% arch-check: tracker-cycle
sequenceDiagram
    participant Scheduler
    participant PollCycle
    participant GatewayClient as GatewayClient (contract, HTTP)
    participant HealthRules
    participant DB as DB (one AsyncSession)
    participant Notifier
    participant Retention
    participant Heartbeat

    Scheduler->>PollCycle: run(early)
    PollCycle->>GatewayClient: health() GET /health
    GatewayClient-->>PollCycle: Health, or GatewayError becomes None
    opt gateway is locatable
        PollCycle->>GatewayClient: devices(refresh) GET /devices
        GatewayClient-->>PollCycle: list of Device, or GatewayError becomes devices_error
    end
    PollCycle->>HealthRules: on_cycle_health(health, at, devices_error)
    Note right of PollCycle: events: GatewayAuthRequired, AuthRestored, GatewayDown, GatewayRecovered
    opt device list arrived
        par each device, locate_concurrency at a time
            PollCycle->>GatewayClient: locate(device_id) POST /devices/id/locate
            GatewayClient-->>PollCycle: LocateResult, or GatewayError
        end
        Note right of PollCycle: an unexpected exception becomes tracker_error for that device
        critical _save (private): one write transaction, after all network calls
            PollCycle->>DB: upsert_devices(devices)
            loop each located device
                PollCycle->>DB: find_last_fix(with_coordinates)
                PollCycle->>DB: save_fixes(fixes)
            end
        option SQLAlchemyError
            Note right of PollCycle: nothing stored, located devices count as failed, rules see nothing
        end
        loop each device
            PollCycle->>HealthRules: on_locate_error(code) or on_locate_ok()
            Note right of PollCycle: on_locate_ok then detect_movement(previous, newest) gives Moved
        end
    end
    rect rgb(240, 240, 240)
        Note right of PollCycle: finally, also on exception or cancellation
        loop each decided event
            PollCycle->>Notifier: send(notification_for(event))
        end
    end
    PollCycle->>Retention: prune_if_due(at)
    Retention->>DB: prune_fixes(cutoff) own transaction, at most every 24 h
    PollCycle->>Heartbeat: ping(ok=healthy)
    PollCycle-->>Scheduler: CycleReport(skipped)
    opt skipped and retry_interval_s below poll_interval_s
        loop every retry_interval_s until the next deadline
            Scheduler->>GatewayClient: health() GET /health
        end
        Note right of Scheduler: locatable again, so run(early=True) at once
    end
    Note over Scheduler,PollCycle: an unexpected exception reaches Scheduler, which logs it and pings ok=False
```

## Alert rules

`HealthRules` (in `domain.health`) turns the cycle's health answer and each locate result into
events, on the edge only: an alert fires once when a state is entered, and its recovery once when
it is left. Three independent regions run side by side. The last one exists once per device id.
`Moved` is not here: it is stateless, decided from the stored previous fix (see the cycle above).

Priorities (`domain.notifications`): high for `GatewayAuthRequired`, `GatewayDown` and
`LocateFailing`; low for the three recoveries (`AuthRestored`, `GatewayRecovered`,
`LocateRecovered`); normal for `Moved`.

Derived from: `domain/health.py` (`HealthRules`, `LOCATE_POLICY`, `is_locatable`),
`domain/events.py`, `domain/notifications.py`.

```mermaid
%% arch-check: tracker-alerts
stateDiagram-v2
    state "HealthRules" as Rules {
        [*] --> AuthOk
        AuthOk --> AuthRequired : auth not ok / GatewayAuthRequired
        AuthRequired --> AuthOk : auth ok / AuthRestored
        --
        [*] --> Up
        Up --> Unhealthy : unreachable, not locatable or device list failed
        Unhealthy --> Unhealthy : unhealthy again, n plus 1
        Unhealthy --> Down : n reaches gateway_down_after_cycles / GatewayDown
        Unhealthy --> Up : cycle fine, silent
        Unhealthy --> Up : auth not ok, count reset
        Down --> Up : locatable and devices listed / GatewayRecovered
        --
        [*] --> LocateOk
        LocateOk --> Counting : counted error
        Counting --> Counting : counted error, n plus 1
        Counting --> Failing : n reaches locate_fail_threshold / LocateFailing
        LocateOk --> Failing : ALERT_NOW code / LocateFailing
        Counting --> Failing : ALERT_NOW code / LocateFailing
        Counting --> LocateOk : locate ok, silent
        Failing --> LocateOk : locate ok / LocateRecovered
    }
```

Reading it:

- **Auth region.** Any auth state other than ok raises `GatewayAuthRequired` once and resets the
  unhealthy count (an auth problem is not `GatewayDown`). Auth back to ok raises `AuthRestored`,
  then the cycle is judged normally.
- **Availability region.** `Unhealthy` counts consecutive cycles; the first one records
  `down_since`. An auth-required cycle sets the count back to zero without leaving `Down`. A
  `Down` gateway that stays unhealthy stays `Down` without a second alert.
- **Locate region** (one per device). Codes with policy `HEALTH_PATH` change nothing here; the
  health region owns them. `ALERT_NOW` codes fail at the first occurrence. Every other code
  counts, unknown ones too. Which code has which policy:
  [contract.md](contract.md#problem-codes-and-what-the-tracker-does-with-them). A failing device stays `Failing` on further errors without a new alert.
- **Restart.** All three regions start fresh, so an alert can repeat.

## Stored data

Derived from: `domain/models.py` (`TrackedDevice`, `LocationFix`) and the schema snapshot
`packages/tracker/tests/persistence/data/schema.txt`, which the tests freeze. `NULL` means the
column is nullable (a fix may have no coordinates). The three `UK` columns of `fixes` form
the unique constraint `uq_fix_device_observed_source`, which is what dedupes a fix.

```mermaid
%% arch-check: tracker-data
erDiagram
    devices ||--o{ fixes : "device_id"
    devices {
        text id PK
        text name
        text type
        text manufacturer "NULL"
        text model "NULL"
        datetime first_seen_at
        datetime last_listed_at
    }
    fixes {
        int id PK
        text device_id FK, UK
        datetime observed_at UK
        datetime received_at
        float latitude "NULL"
        float longitude "NULL"
        float altitude_m "NULL"
        float accuracy_m "NULL"
        text source UK
        text status
        text semantic_label "NULL"
        int battery_pct "NULL"
    }
```

- Rows are built from contract models: `TrackedDevice.from_listing` from a `Device`,
  `LocationFix.from_report` from a `LocationReport`. Datetimes are stored as naive UTC and read
  back aware (`AwareUtcDateTime`); naive input is rejected.
- Retention deletes fixes by `observed_at`; devices are never deleted. `first_seen_at` is set on
  insert and kept on later upserts.
- The schema is created with `create_all` on `run`; the read-only commands refuse a database that
  does not exist. There are no migrations. Indexes (`ix_fix_device_observed`, `ix_fix_observed`)
  are in the snapshot.

## Public interface

**CLI** `findhub-tracker` (`app.cli.main`; container command `findhub-tracker run`): `run` (poll
until SIGTERM or SIGINT), `status [--no-gateway]`, `history DEVICE [--since | --days | --limit]`,
`export [--format csv|json] [--device] [--since] [--until] [--out]`. `DEVICE` is an exact id or a
unique case-insensitive name. Output is pinned by `tests/app`.

**Settings** (`TrackerSettings`, no prefix, also read from `.env`): `GATEWAY_URL`,
`GATEWAY_TOKEN`, `DATABASE_URL`, `POLL_INTERVAL_S`, `RETRY_INTERVAL_S`, `LOCATE_TIMEOUT_S`
(bounded by the contract), `LOCATE_CONCURRENCY`, `MOVE_THRESHOLD_M`, `LOCATE_FAIL_THRESHOLD`,
`GATEWAY_DOWN_AFTER_CYCLES`, `RETENTION_DAYS`, `HEALTHCHECKS_URL`, `NOTIFIER` (only `log`),
`LOG_LEVEL`. Defaults are in `app/settings.py`.

## Owner notes

(none yet: add "I don't get this part" notes here.)
