# Map: `findhub_tracker` (packages/tracker)

State: `dev` 3723424 (= `rewrite-v1` + docs). Numbers and import graph: [../refactor/baseline.md](../refactor/baseline.md).
Describes what is; judgement is in `docs/refactor/findings/tracker.md`.

## 1. Purpose

The tracker polls the gateway on a fixed schedule (over HTTP, through `findhub_contract`), stores
every location fix in SQLite, and turns movement and health changes into notifications and a
heartbeat ping. It also offers read-only CLI views (`status`, `history`, `export`) of that history.

## 2. Modules

12 modules, flat, 1148 source lines. "Layer" says what the module is today in rubric terms.

| module | responsibility | key public names | layer today |
|---|---|---|---|
| `domain` | frozen dataclasses for stored data and events; report-to-fix conversion | `LocationFix`, `DeviceInfo`, `fix_from_report`, `Moved`, `AuthRequired`, `AuthRestored`, `GatewayDown`, `GatewayRecovered`, `LocateFailing`, `LocateRecovered`, `DomainEvent` | domain |
| `geo` | great-circle distance | `haversine_m`, `EARTH_RADIUS_M` | domain |
| `rules` | movement detection and the in-memory health/alert state machine | `movement`, `locatable`, `HealthRules` | domain |
| `service` | one poll cycle and the fixed-rate loop with early-retry probing | `TrackerService`, `CycleReport`, `utcnow` | services |
| `notify` | notification type, `Notifier` protocol, log backend, event-to-message mapping, factory | `Notification`, `Notifier`, `LogNotifier`, `notification_for`, `build_notifier` | mixed: domain mapping + adapter + wiring |
| `heartbeat` | Healthchecks-style GET ping, errors swallowed | `Heartbeat` | adapters |
| `source` | protocol for the gateway and its `GatewayClient` implementation | `LocationSource`, `GatewaySource` | adapters |
| `db` | SQLAlchemy Core tables, `UtcDateTime` type, engine + schema creation | `metadata`, `devices_table`, `fixes_table`, `UtcDateTime`, `make_engine` | adapters (persistence) |
| `store` | synchronous repository over the Core tables | `Store` | adapters (persistence) |
| `settings` | env-var configuration | `TrackerSettings` | app |
| `cli` | argparse entry point, wiring for `run`, and the read-only commands | `main` | app |
| `__init__` | `__version__` | | |

## 3. Dependencies

Internal (from the generated graph, grouped by layer; no cycles):

```mermaid
flowchart LR
    subgraph app
      cli; settings
    end
    subgraph services
      service
    end
    subgraph adapters
      source; store; db; heartbeat; notify
    end
    subgraph domain_
      domain; rules; geo
    end
    cli --> service & source & store & heartbeat & notify & settings & domain
    service --> source & store & heartbeat & notify & rules & settings & domain
    notify --> domain & settings
    store --> db & domain
    rules --> domain & geo
```

`findhub_contract` is imported by `cli`, `domain`, `rules`, `service`, `settings`, `source`.
Third-party: `sqlalchemy` (`db`, `store`; incl. `dialects.postgresql` and `dialects.sqlite`),
`httpx` (`cli`, `heartbeat`), `pydantic`/`pydantic_settings` (`settings`). Declared deps
(`pyproject.toml`): `findhub-contract`, `sqlalchemy>=2.1`, `pydantic-settings`, `httpx`; no `aiosqlite`.
`ruff.toml` bans `findhub_gateway` (GPL boundary).

## 4. Public interface

**CLI** `findhub-tracker` (`cli.main`; container `CMD findhub-tracker run`):
`run` (poll until SIGTERM/SIGINT) · `status [--no-gateway]` · `history DEVICE [--since ISO | --days N] [--limit 50]`
· `export [--format csv|json] [--device D] [--since ISO] [--until ISO] [--out PATH|-]`.
`DEVICE` is an exact id or a unique case-insensitive name (`cli._resolve`); failure prints
candidates to stderr and exits 2. Output format of these commands is behaviour-pinned by `tests/test_cli.py`.

**Settings** (`TrackerSettings`, no prefix, also read from `.env`): `GATEWAY_URL`, `GATEWAY_TOKEN`,
`DATABASE_URL` (default relative `sqlite:///data/tracker/tracker.db`; compose sets `sqlite:////data/tracker.db`),
`POLL_INTERVAL_S` 300, `RETRY_INTERVAL_S` 30, `LOCATE_TIMEOUT_S` 65 (from contract), `LOCATE_CONCURRENCY` 2,
`MOVE_THRESHOLD_M` 100, `LOCATE_FAIL_THRESHOLD` 3, `GATEWAY_DOWN_AFTER_CYCLES` 2, `RETENTION_DAYS` 90,
`HEALTHCHECKS_URL`, `NOTIFIER` (only `log`), `LOG_LEVEL`.

**Tables** (`db.py:49`, `db.py:61`):
- `devices`: `id` PK, `name`, `type`, `manufacturer?`, `model?`, `first_seen_at`, `last_listed_at`.
- `fixes`: `id` autoincrement, `device_id` FK, `observed_at`, `received_at`, `latitude?`, `longitude?`,
  `altitude_m?`, `accuracy_m?`, `source`, `status`, `semantic_label?`, `battery_pct?`;
  unique `(device_id, observed_at, source)`; indexes `(device_id, observed_at)` and `(observed_at)`.

## 5. Main flows

**(a) Startup.** `cli.main` (`cli.py:256`) parses args, builds `TrackerSettings()`, calls `_setup_logging`
(UTC timestamps, httpx quiet). `run` → `asyncio.run(_run(settings))` (`cli.py:120`): `Store.from_url` in a
thread (creates dir, engine, schema), signal handlers set an `asyncio.Event`, opens `GatewayClient` and a
separate `httpx.AsyncClient` (heartbeat only), builds `GatewaySource`, `build_notifier(settings)`,
optional `Heartbeat`, then `TrackerService(...)`; the service itself builds `HealthRules` from settings
(`service.py:85`). `TrackerService.run_forever(stop)` (`service.py:174`) runs `run_cycle` at a fixed rate;
any exception is logged and pings heartbeat `fail`. After a skipped cycle, `_probe_until` polls
`source.health()` every `retry_interval_s`; once `locatable`, the next cycle starts at once (`early=True`).

**(b) One poll cycle** — `TrackerService.run_cycle` (`service.py:91`, 82 lines, complexity 15):
1. `_maybe_prune(at)`: first cycle, then every 24 h (`_PRUNE_EVERY`), `Store.prune` in a thread.
2. `_health()` → `Health | None` (gateway errors become `None`). `healthy` = status OK and auth OK.
3. If `rules.locatable(health)`: `source.devices()`; a `GatewayError` sets `devices_error` and `healthy=False`.
4. `HealthRules.on_cycle_health(health, at, devices_error=...)` → `AuthRequired/Restored`, `GatewayDown/Recovered`.
5. Contract `Device` → `DeviceInfo` (built inline, `service.py:121`) → `Store.upsert_devices` in a thread.
6. `_locate_all`: `TaskGroup` + `Semaphore(locate_concurrency)`; each `GatewaySource.locate` →
   `GatewayClient.locate(id, timeout_s=...)`; `GatewayError` is kept as the outcome value.
7. Per device: error → `HealthRules.on_locate_error` (counts only `_COUNTED_CODES`, alerts at once on
   `decrypt_failed`); success → `_persist`: `fix_from_report` per report, then in one thread call
   `Store.last_fix(with_coordinates=True)` and `Store.save_fixes`; `rules.movement(prev, newest_with_coords)`
   → `Moved`; then `HealthRules.on_locate_ok` → `LocateRecovered`.
8. `_notify`: `notification_for(event)` → `Notifier.send`, each failure logged and skipped.
9. `Heartbeat.ping(ok=healthy)`; one summary log line; returns `CycleReport` (only `.skipped` is used by the loop).

**(c) `status`** — `cli._status` (`cli.py:157`), synchronous: unless `--no-gateway`,
`asyncio.run(_gateway_line(settings))` opens its own `GatewayClient` (5 s timeout, `_HEALTH_TIMEOUT_S`)
and prints status/auth or `unreachable`. Then `Store.fix_counts()`, `Store.devices()`, and per device
`Store.last_fix(id)` (any fix, coordinates or not), printed with `_iso`/`_age`.

## 6. Persistence as it is

- Schema: SQLAlchemy Core `Table`s in `db.py`, created with `metadata.create_all` on every
  `make_engine` call (every CLI invocation); no migrations. `UtcDateTime` stores naive UTC and
  rejects naive input.
- Engine: sync `create_engine`; for SQLite `check_same_thread=False` (threads), `StaticPool` for
  in-memory, WAL + foreign keys via a `connect` event. Never disposed.
- Rows ↔ domain: `store._to_fix/_to_device` build dataclasses from row mappings by matching
  `dataclasses.fields` names (`store.py:15`); writes use `dataclasses.asdict`. `first_seen_at` is set
  on insert (`store.py:48`) but is not a `DeviceInfo` field, so it is never read back.
- Transactions: each `Store` method opens its own `engine.begin()` or `engine.connect()`; a poll
  cycle is several independent transactions (upsert, then per device a read and a write).
- Upserts use dialect-specific `insert(...).on_conflict_*`, chosen per call by `Store._insert`
  (`store.py:38`): `postgresql` or `sqlite`.
- Async ↔ sync: the service wraps each store call in `asyncio.to_thread` (`service.py:132`, `:258`,
  `:285`); `_run` builds the store in a thread; `status`/`history`/`export` call it directly, sync.

## 7. Surprising or hard to follow

1. Three notions of "OK": `healthy` (status OK and auth OK; drives heartbeat), `rules.locatable`
   (auth OK and status not down/degraded, so `unknown` is locatable; drives skipping), and
   `HealthRules.should_locate()` (`rules.py:212`), which only the tests call.
2. One concept, three shapes: contract `Device`/`LocationReport` → `DeviceInfo`/`LocationFix`
   dataclasses → Core tables, glued by field-name matching. The two conversions live in different
   places (`domain.fix_from_report` vs inline in `run_cycle`).
3. The store is sync and opens its own transactions while everything around it is async; reading
   the previous fix and saving new ones are two transactions inside one thread call.
4. Postgres support exists only in `Store._insert`; settings, docs and compose are SQLite-only.
5. `GatewaySource` forwards three calls and adds only the locate timeout; it and `LogNotifier`
   explicitly subclass their `Protocol`s. `FakeSource` in tests is the second implementation.
6. `TrackerService` receives collaborators but builds `HealthRules` itself and reads `settings`
   inside its methods; `notify.build_notifier` also reads settings. `cli` imports `utcnow` from `service`.
7. `HealthRules` state is in memory only: a restart can re-send an alert; prune timing resets too.
8. A non-`GatewayError` from one locate cancels the `TaskGroup`, so the whole cycle fails
   (logged by `run_forever`), not just that device. Locate errors with other codes (e.g. `push_unavailable`, `device_not_found`)
   are neither counted nor reset.
9. Running `status`/`history`/`export` on a fresh machine creates the database directory and an
   empty schema as a side effect.
10. Tuning constants as literals: `_PRUNE_EVERY` 24 h, `Heartbeat` timeout 10 s, `_HEALTH_TIMEOUT_S` 5 s.

## Owner notes

(none yet: add "I don't get this part" notes here.)
