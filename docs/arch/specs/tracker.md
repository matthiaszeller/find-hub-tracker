# Diagram spec: tracker (`packages/tracker`, `findhub_tracker`)

State: `dev` f19b3a1 (after R06–R09). Specs what to draw, not the drawings. Trusts the code over
`docs/arch/tracker.md` (stale: still describes the flat pre-R06 layout).

## Proposed set (4) and what was dropped

| id | diagram | type | answers, in one line |
|---|---|---|---|
| T1 | Layers and modules | Mermaid `flowchart` | where does code live, what may import what |
| T2 | One poll cycle | Mermaid `sequenceDiagram` | what happens in which order, where a fix is written |
| T3 | Alert rules | Mermaid `stateDiagram-v2` | when does an alert (and its recovery) fire |
| T4 | Stored data | Mermaid `erDiagram` | what is stored, keys, what dedupes a fix |

Dropped: **runtime object graph** (`app/wiring.py` is 83 readable lines, and T2's participants are
those objects); **read-only CLI flow** (`status`/`history`/`export` are straight-line functions in
`app/commands.py`; T1's edge `app → persistence` says they bypass services); **locate policy as a
diagram** (it is a table, `LOCATE_POLICY` in `domain/health.py:47`; T3 shows only its three
outcomes). Mermaid in Markdown for all: renders on GitHub, diffs in review, no build step.

Shared conventions: node ids are module paths relative to `findhub_tracker` (`services.poll_cycle`)
or public class names (`PollCycle`), so a reader can grep them. No private names (`_save`,
`_Saved`) except where the label says "(private)". No line numbers in diagrams (they rot); the
source list under each diagram names files.

---

## T1 — Layers and modules

1. **Questions**: Which layer is a module in? May `services` import `adapters`? Who reads settings?
   Where is the GPL boundary? Why does the read-only CLI not go through a service? Which external
   libraries does each layer use?
2. **Type**: `flowchart TB`, one `subgraph` per layer, top to bottom in `.importlinter` order
   (`app`, `services`, `persistence | adapters` side by side, `domain`).
3. **Elements**: every non-empty module as a node inside its layer subgraph (20 today); `errors`
   as a node outside the layers (the contract does not cover it); externals as one node each:
   `findhub_contract`, `sqlmodel / sqlalchemy`, `aiosqlite`, `httpx`, `pydantic-settings`.
   `findhub_gateway` as a crossed-out node (forbidden). No responsibilities in nodes: the map's
   module table has them.
4. **Edges**: layer-to-layer only (subgraph → subgraph), solid, labelled with what crosses, e.g.
   `services → adapters: Heartbeat (concrete; Notifier is a port)`, `services → persistence:
   queries, SessionFactory`, `app → persistence: read-only CLI calls queries directly`,
   `app → *: wiring builds`. Externals: one edge per layer that uses them. Forbidden imports as
   dashed edges ending in `✗`: `domain ✗ httpx, aiosqlite, GatewayClient, async engine/session`
   (import-linter + `domain/ruff.toml`), `non-app ✗ app.settings`, `tracker ✗ findhub_gateway`.
5. **Granularity**: modules as nodes, edges at layer level only.
6. **Not shown**: module-to-module imports (~30 cross-layer ones alone; `make stats` §2 has them,
   linked); `__init__` modules (empty); tests (they mirror the tree).
7. **Budget**: ≤ 30 nodes, ≤ 15 solid + ≤ 4 dashed edges.
8. **Source / upkeep**: `packages/tracker/.importlinter`, `src/findhub_tracker/domain/ruff.toml`,
   `packages/tracker/ruff.toml`, the tree under `src/findhub_tracker/`, `make stats` §2.
   **Checkable**: node set = module list from `scripts/arch_stats.py`; subgraph order = layers in
   `.importlinter`. Each drawn layer edge must exist in the stats graph.

Sketch (not final):
```
subgraph app: app.cli, app.commands, app.wiring, app.settings
subgraph services: services.poll_cycle, .scheduler, .retention, .cycle_report, .ports, .clock
subgraph persistence: persistence.database, persistence.queries   | subgraph adapters: adapters.heartbeat, adapters.log_notifier
subgraph domain: domain.models, .events, .health, .movement, .notifications, .geo
errors (outside)   ext: findhub_contract, sqlmodel/sqlalchemy, aiosqlite, httpx, pydantic-settings
app -->|wiring builds everything| services & persistence & adapters & domain
app -->|status/history/export: queries directly| persistence
services -->|queries, SessionFactory| persistence ; services -->|Heartbeat (no port)| adapters
persistence & adapters & services -->|tables, events, rules| domain
domain -->|Device, LocationReport, Health, ProblemCode| findhub_contract
domain -.-x httpx / aiosqlite / GatewayClient ; tracker -.-x findhub_gateway
```

## T2 — One poll cycle

1. **Questions**: In what order are health, devices, locates, writes, rules, notifications, prune
   and heartbeat done? Where is a fix written, and in which transaction? What is lost if the
   database fails (nothing half-written; rules not fed for located devices)? Are decided alerts
   sent when the cycle crashes? What does a skipped cycle trigger (early probing)? Which HTTP calls
   reach the gateway?
2. **Type**: `sequenceDiagram` with `alt`/`opt`/`par`/`loop` blocks and `critical` for the write
   transaction.
3. **Participants (8)**: `Scheduler`, `PollCycle`, `GatewayClient` (labelled "contract, HTTP"),
   `HealthRules`, `DB` (one `AsyncSession`; calls are `queries.*`), `Notifier`, `Retention`,
   `Heartbeat`. Pure domain calls (`movement`, `notification_for`, `TrackedDevice.from_listing`,
   `LocationFix.from_report`) appear as notes on `PollCycle`, not as participants.
4. **Messages**: as in the sketch, labelled `method(args)` plus the HTTP route, return shown only
   where it branches (`Health | None`, `LocateResult | GatewayError`, unexpected → `tracker_error`).
   Must-have notes: write transaction comes after *all* network calls; `find_last_fix` is read
   before `save_fixes` (that is `previous` for `Moved`); on `SQLAlchemyError` nothing is stored and
   located devices count as failed in the report, but the rules see nothing; notify runs in `finally` (also on
   exception or cancellation); prune is its own transaction, ≤ once per 24 h; probes never feed
   rules, notifier or heartbeat; an unexpected exception reaches `Scheduler`, which logs it and
   pings `ok=False`.
5. **Granularity**: public methods and HTTP routes; private steps (`_check_gateway`, `_save`) only
   as `rect` group labels, because they are where a reviewer jumps into the code.
6. **Not shown**: gateway internals (gateway diagrams), wire shapes (contract diagram), the
   `CycleRun` bookkeeping and log line, `refresh` flag mechanics beyond one note
   (`device_not_found` → next listing refreshes), settings values, retries inside httpx.
7. **Budget**: 8 participants, ≤ 24 messages, ≤ 6 blocks.
8. **Source / upkeep**: `services/poll_cycle.py` (`PollCycle.run` is the spine),
   `services/scheduler.py`, `services/retention.py`, `services/cycle_report.py` (`healthy`,
   `skipped`), `persistence/queries.py`. Not automatically checkable; `tests/services/
   test_poll_cycle.py` test names map to its `alt` branches; a reviewer of a phase touching
   `poll_cycle.py` re-reads T2.

Sketch (not final):
```
Scheduler->>PollCycle: run(early)
PollCycle->>GatewayClient: health()  GET /v1/health
opt is_locatable(health)  PollCycle->>GatewayClient: devices(refresh)  GET /v1/devices
PollCycle->>HealthRules: on_cycle_health(health, devices_error) → Auth*/GatewayDown/Recovered
par each device (Semaphore)  PollCycle->>GatewayClient: locate(id)  POST …/locate
critical one write transaction  PollCycle->>DB: upsert_devices; find_last_fix; save_fixes
  option SQLAlchemyError: nothing stored, cycle unhealthy
loop each device  PollCycle->>HealthRules: on_locate_error | on_locate_ok (+ movement → Moved)
Note finally: PollCycle->>Notifier: send(notification_for(e)) for each event
PollCycle->>Retention: prune_if_due(at)   PollCycle->>Heartbeat: ping(ok=healthy)
PollCycle-->>Scheduler: CycleReport(skipped)
loop skipped: Scheduler->>GatewayClient: health() every retry_interval_s → run(early=True)
```

## T3 — Alert rules (`HealthRules`)

1. **Questions**: When does `GatewayDown` fire, and what counts as an unhealthy cycle? Does an auth
   problem also raise `GatewayDown` (no)? How many failed locates before `LocateFailing`, and which
   codes skip the count? When do recoveries fire? What happens to the state on restart?
2. **Type**: `stateDiagram-v2` with three concurrent regions (`--`): gateway auth, gateway
   availability, per-device locate (one instance per device id).
3. **Elements**: auth `AuthOk`, `AuthRequired`; availability `Up`, `Unhealthy(n)`, `Down`;
   locate `Ok`, `Counting(n)`, `Failing`. A legend note: event → notification priority (high:
   `GatewayAuthRequired`, `GatewayDown`, `LocateFailing`; low: the recoveries; normal: `Moved`).
4. **Transitions**, labelled `trigger [guard] / event`: auth not ok `/ GatewayAuthRequired`; auth ok
   `/ AuthRestored`; unreachable, not locatable or device list failed → `Unhealthy(n+1)`;
   `[n ≥ gateway_down_after_cycles] / GatewayDown(reason)`; locatable and devices listed from
   `Down` `/ GatewayRecovered(down_since)`, from `Unhealthy` silently; counted locate error →
   `Counting(n+1)`; `[n ≥ locate_fail_threshold]` or an `ALERT_NOW` code (`unauthorized`,
   `decrypt_failed`) `/ LocateFailing`; locate ok from `Failing` `/ LocateRecovered`, from
   `Counting` silently. Notes: `HEALTH_PATH` codes (`auth_required`, `push_unavailable`) change
   nothing; an auth-required cycle resets the unhealthy count; state is in memory only (a restart
   may re-send an alert); `Moved` is stateless (decided from the stored previous fix, T2).
5. **Granularity**: states of `HealthRules`' private fields, named for what they mean; codes only
   by policy class, with the table linked, not copied.
6. **Not shown**: the full code → policy table; `COUNT_AND_REFRESH`'s refresh flag (lives in
   `PollCycle`, T2); `is_healthy` vs `is_locatable` beyond one note ("`unknown` status is
   locatable but not healthy: it counts as Up here but pings the heartbeat as failed").
7. **Budget**: ≤ 9 states, ≤ 14 transitions, ≤ 4 notes.
8. **Source / upkeep**: `domain/health.py` (`HealthRules`, `LOCATE_POLICY`, `is_locatable`),
   `domain/events.py`, `domain/notifications.py` (priorities). `tests/domain/test_health.py` pins
   every transition; not machine-checked.

Sketch (not final):
```
state Auth { AuthOk --> AuthRequired : auth≠ok / GatewayAuthRequired ; AuthRequired --> AuthOk : auth ok / AuthRestored }
--
state Availability { Up --> Unhealthy : unreachable | not locatable | devices failed
  Unhealthy --> Down : [n ≥ down_after] / GatewayDown ; Unhealthy --> Up : ok ; Down --> Up : ok / GatewayRecovered }
--
state Locate_per_device { Ok --> Counting : counted error ; Counting --> Failing : [n ≥ threshold] / LocateFailing
  Ok --> Failing : ALERT_NOW / LocateFailing ; Counting --> Ok : ok ; Failing --> Ok : ok / LocateRecovered }
```

## T4 — Stored data

1. **Questions**: Which tables exist and how do they relate? What makes a fix a duplicate? Which
   columns may be null (a fix without coordinates)? What is deleted by retention (fixes by
   `observed_at`; devices never)? Where do rows come from (contract `Device`, `LocationReport`)?
2. **Type**: `erDiagram`; it is the notation reviewers expect for tables, and it supports PK/FK/UK
   markers and column comments.
3. **Elements**: `devices` and `fixes`, every column with SQL type; `NULL` as a comment; the three
   `uq_fix_device_observed_source` columns marked `UK`. A note under the diagram (prose, two lines):
   `TrackedDevice.from_listing` and `LocationFix.from_report` build rows from contract models;
   datetimes are stored naive UTC and read aware (`AwareUtcDateTime`).
4. **Edges**: one: `devices ||--o{ fixes : device_id`.
5. **Granularity**: columns, as in the schema snapshot.
6. **Not shown**: indexes (in the snapshot; they don't change understanding), SQLite pragmas, the
   contract models' fields (contract diagram).
7. **Budget**: 2 entities, 1 relation, ~19 attributes.
8. **Source / upkeep**: `domain/models.py`; **checkable** against
   `tests/persistence/data/schema.txt` (column names, nullability, PK/FK/UK), which R01's test
   already pins.

Sketch: `devices { string id PK; string name; string type; string manufacturer "NULL"; … }`,
`fixes { int id PK; string device_id FK,UK; datetime observed_at UK; string source UK; … }`.

---

## Placement and links

- Diagrams live in `docs/arch/tracker.md` (the map), each next to the prose it illustrates; this
  spec stays in `docs/arch/specs/`. The map is due for its R14 rewrite anyway.
- The overview shows the tracker as one box with its three HTTP calls and its database; T1–T4
  link up to it. T1's `findhub_contract` node and T2's `GatewayClient` link to the contract
  diagram; T2 names routes only and links to the gateway diagrams for what happens behind them.
  Wire types (`Health`, `Device`, `LocateResult`, `ProblemCode`) are drawn only in the contract
  diagram.

## Open questions for the owner

1. **T4 at all?** Two tables could be a prose list. *Recommend keep*: tiny, and checkable against
   the schema snapshot, so it cannot rot silently.
2. **Automatic checks**: a small `scripts/check_arch_diagrams.py` comparing T1's node set and
   layer order with the source tree and `.importlinter`, and T4's columns with `schema.txt`, run
   by `make check`? *Recommend yes* for T1/T4 only; T2/T3 stay reviewer-checked.
3. **Diagrams inside the map or in a separate `docs/arch/tracker-diagrams.md`?** *Recommend
   inside the map*: one page per package, as rubric §6 says.
4. **T3 per-device region**: draw it once with "(one per device)" or leave per-device locate to
   prose? *Recommend draw it*: "when does `LocateFailing` fire" is the most asked rule question.
