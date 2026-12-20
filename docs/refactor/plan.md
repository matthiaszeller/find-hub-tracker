# Refactor v2 — plan

Step E of [workflow.md](workflow.md). Rubric: [../code-style.md](../code-style.md). Findings and
owner triage: [findings/](findings/) (`C-`, `T-`, `G-` ids). Agents, branches and the per-phase
loop: [../orchestration.md](../orchestration.md). Baseline: tag `rewrite-v1`, numbers in
[baseline.md](baseline.md).

## How to read a phase

- **Must be true** and **Behaviour changes** are binding. If one is wrong or impossible, stop and
  report. A behaviour change that is not listed is a bug in the phase.
- *How* is the implementer's, within the rubric. The cited findings explain the problem and
  propose a change; the proposal is guidance, not a spec.
- Every phase is done only when `make check` is green and the phase's **Done when** holds.
  Behaviour-pinning tests (gateway API tests, the R01 round-trip and schema tests, CLI output
  tests, recorded Google fixtures) pass **unchanged**, except where the phase lists the change.
- Every phase reruns `make stats` and reports the size and complexity change of the modules it
  touched (two or three lines).
- Read only the files the phase names, their tests, and the code they import.

## Ruff and import-linter rollout

R06 (tracker) and R10 (gateway) switch on ruff `C901` (max 10), `PLR0913` (max 5) and `PLR0915`,
and `import-linter` (root dev dependency, `lint-imports` run by `make check`, contracts from the
findings' target layouts). Existing violations get a per-file ignore or an `ignore_imports` entry,
each with a comment naming the phase that removes it. That phase removes it. R14 checks that none
is left. Ignores for tests and dev scripts (`scripts/`) name R14: there they are fixed or recorded
as owner-approved exemptions in `code-style.md` §8, one policy for both packages.

Logger names follow `__name__`, so the layout phases change the `%(name)s` shown in log lines
(R06/R10 reviews). Accepted: nothing filters on them and `gateway-api.md` does not cover logs. Old
names are not pinned.

## Phase map

| #   | Phase                                                   | Findings                 | Assignee    | Risk | Depends on | Parallel with |
|-----|---------------------------------------------------------|--------------------------|-------------|------|------------|---------------|
| R01 | Safety-net tests: client↔gateway round trip, DB schema  | C-03, T-02 (test)        | implementer | low  | —          | R02, R03      |
| R02 | Tracker bugs: locate timeout bounds, cycle isolation, error policy, prune | C-05, T-11, T-12, T-13 | implementer | high | —   | R01, R03      |
| R03 | Gateway bugs: startup failure, joiner deadline, proxy   | G-12, G-13, G-14         | implementer | high | —          | R01, R02      |
| R04 | Gateway auth state read once                            | G-08 (behaviour)         | implementer | med  | R03        | R02           |
| R05 | Contract errors and client; delete `GatewaySource`      | C-01, C-02, C-04, T-06   | implementer | high | R01–R04    | —             |
| R06 | Tracker layout (move and split, no logic change)        | T-01                     | implementer | low  | R05        | R10–R13       |
| R07 | Tracker persistence: SQLModel, async, transactions      | T-02, T-03, T-05         | implementer | high | R06        | gateway track |
| R08 | Tracker services: one health notion, split the cycle    | T-07, T-08               | implementer | med  | R07        | gateway track |
| R09 | Tracker wiring, notifier, CLI                            | T-04, T-09, T-10         | implementer | med  | R08        | gateway track |
| R10 | Gateway layout (move and split, no logic change)        | G-01, G-06, G-10         | implementer | low  | R05        | R06–R09       |
| R11 | Gateway API and wiring                                  | G-02, G-03, G-08, G-09   | implementer | high | R10        | tracker track |
| R12 | Gateway locate, push, timeouts                          | G-05, G-07, G-09, G-11   | implementer | med  | R11        | tracker track |
| R13 | Gateway host login out of the CLI                       | G-04                     | implementer | high | R10        | R11, R12 (other files) |
| R14 | Code leftovers, ignores, exports                         | review leftovers         | implementer | low  | all        | —             |
| R15 | Architecture docs: diagrams, drift check, close out     | workflow step G          | implementer + reviewer | low | R14 | —        |
| R16 | Code findings from the R15 diagram review               | R15 review               | implementer | low  | R15        | —             |

Waves (owner reviews `dev` after each; `main` is fast-forwarded and tagged `refactor-v2` only at the end):
**W0** R01–R04 (bugs and safety net) · **W1** R05 (contract) · **W2** R06–R09 (tracker) and
**W3** R10–R13 (gateway), run as two parallel tracks and reviewed separately · **W4** R14, R15, R16.

---

## W0 — bugs and safety net (today's structure)

### R01 — Safety-net tests

Tests only; no source changes.

- Gateway `tests/test_contract_roundtrip.py`: the real `findhub_contract.GatewayClient` talks to
  `create_app` with the FakeGoogle backend over `httpx.ASGITransport`. Covers health, devices,
  a successful locate, a wrong token, and at least `auth_required`, `device_not_found` and
  `locate_timeout` as the client sees them (code, HTTP status). This is the test that keeps both
  sides of the contract honest through R05–R13.
- Tracker `tests/test_schema_snapshot.py`: build the database with today's code on a temp file
  and compare a normalised dump (tables, columns with type/nullability/default, indexes, unique
  constraints, foreign keys) to a checked-in `tests/data/schema.txt`. R07 must keep it identical.

**Done when** both tests pass on today's code and fail when the snapshot or a route's problem code
is changed by hand (check once, then revert).

### R02 — Tracker bugs (plus C-05's contract part)

**Must be true**
- `LOCATE_TIMEOUT_S` is bounded by the contract's locate-request min/max (use the contract's
  constants, don't copy numbers); an out-of-range value fails at startup with a settings error.
  `GatewayClient.locate(timeout_s=0)` is no longer turned into the default: only `None` means
  default.
- One device's unexpected exception during locate is logged with the device id and handled as a
  failed locate of that device (counted, policy below); the other devices' locates continue and
  the cycle completes.
- Alerts decided in a cycle are not lost: if the cycle fails after the rules decided an alert,
  either the alert is still sent or the rule state is not advanced (so it is decided again).
- Locate error policy: one explicit, exhaustive table from every `ProblemCode` (and "unknown
  code") to what the tracker does (count towards `LocateFailing`, alert now, or follow the health
  path). Follow `docs/rewrite/gateway-api.md`'s "tracker should" guidance; anything it leaves open
  counts. Unknown codes count. `device_not_found` counts and makes the next device listing use
  `refresh=true`. The table goes in the report for review; a parametrised test pins every row.
- A failed prune is retried on the next cycle (timestamp set only after success).

**Behaviour changes** invalid `LOCATE_TIMEOUT_S` fails at startup; `LocateFailing` for codes that
were ignored (`device_not_found`, `unauthorized`, `invalid_request`, unknown) or an alert where the
table says so; occasional `refresh=true` listings; failed prunes retried. The test pinning the old
ignore list (`tests/test_rules_health.py`) is meant to change.

**Out of scope** moving code (R06), async persistence (R07), splitting `run_cycle` (R08).

### R03 — Gateway bugs

**Must be true**
- A failure *or* a hang while starting the Google backend (loading the fork,
  `GoogleSession.open`) never stops the process. Start is bounded by one named timeout; failure
  goes through the push watchdog's restart / give-up path. While it isn't up: health 503
  `degraded` then `down` as the watchdog decides, locate `push_unavailable`, devices
  `internal_error` (G-12).
- A shared locate task is bounded by the locate-request maximum (one named constant). Each caller
  waits for its own `timeout_s`; its 504 names its own `timeout_s`. The shared task is cancelled
  when its last waiter leaves (G-13).
- `channel.proxy` is read inside the error mapping, and a stopped channel no longer returns its
  old proxy (G-14).

**Behaviour changes** exactly the three above. **Done when** tests for each, including a fake
backend whose start raises and one whose start hangs.

### R04 — Gateway auth state read once (G-08, option a)

**Must be true** `secrets.json` is read once at backend start; the state, with the revoked /
incomplete overrides, lives in the backend; no disk read per request. The `auth_required` detail
says "run findhub-auth on the host, then restart the gateway"; README line on re-auth matches.

**Behaviour changes** deleting or corrupting `secrets.json` at runtime no longer changes health;
the detail text. **Out of scope** moving the check to one layer (R11).

---

## W1 — contract

### R05 — Contract errors and client; delete `GatewaySource`

**Must be true**
- Contract errors: `GatewayError(code, *, status, title, detail)` for every problem response and
  `GatewayUnreachable` when no usable response arrived. The nine subclasses, `_BY_CODE` and
  `error_from_problem` are gone. `status` is the HTTP status. A response that arrived but whose
  body does not parse is `GatewayError` with code `bad_response`, a client-side code that is
  *not* part of the wire `ProblemCode` enum (gateway-api.md unchanged). The class docstring says
  callers switch on `code`.
- `GatewayClient` receives an `httpx.AsyncClient` (base URL, bearer token, transport timeouts set
  by whoever builds it) and its default `locate_timeout_s`; a classmethod builds the usual one
  from URL and token. No `transport` parameter. The tracker's heartbeat keeps its own httpx client
  (the bearer token must never reach the heartbeat URL).
- Tracker: `source.py` deleted; the service uses `GatewayClient` directly. Tracker tests use a
  real `GatewayClient` on `httpx.MockTransport` driven by a scripted fake gateway in `tests/`.
  The contract assertions in `tests/test_source.py` move to the contract's tests.
  `bad_response` is in R02's policy table (counts).
- Gateway: its exception is renamed `ProblemError` (C-04). Tracker names that clash with the
  contract (`AuthRequired` event, `UtcDateTime`) are renamed in R06/R07, not here.

**Behaviour changes** the client's Python API (above); `bad_response` instead of `unreachable` in
logs and alerts for unparseable bodies. Wire format unchanged: R01 round-trip passes, with only the
client construction adapted. `test_every_problem_code_maps_to_its_exception` is meant to change
(assert code and status).

---

## W2 — tracker

### R06 — Tracker layout

Move and split modules into the target layout of [findings/tracker.md](findings/tracker.md) §2
(`domain/`, `services/`, `persistence/`, `adapters/`, `app/`, `errors.py`), with tests mirroring
the tree. **No logic changes**: functions move whole. Where a module's content is replaced later
(Core tables, sync store), move it to its future home as is (`persistence/`). Rename the event
`AuthRequired` to a name that doesn't clash with the contract. Switch on ruff and import-linter
per the rollout section, with the contracts from §2.

**Done when** the tree matches §2 (deviations listed with a reason), `lint-imports` passes with
only commented ignores, no test changed except imports and location.

### R07 — Tracker persistence

**Must be true**
- `domain/models.py`: one SQLModel class per table, which is also the domain object the rules
  use; no parallel dataclass; conversions from contract models are constructors on these
  classes. An aware-UTC column type (not named like the contract's `UtcDateTime`).
  `first_seen_at` is readable.
- Schema identical: R01's snapshot test passes unchanged; existing `tracker.db` files open and
  work.
- `persistence/database.py`: async engine on `aiosqlite` (WAL and foreign-key pragmas, in-memory
  for tests), a separate `create_schema`, an `AsyncSession` factory. `persistence/queries.py`:
  functions that take an `AsyncSession` and never begin, commit or open sessions.
- One poll cycle: all network calls first, then one write transaction owned by the cycle. No
  `asyncio.to_thread` left in the tracker; no Postgres code.
- Only `run` creates the data directory and schema. `status`, `history` and `export` on a missing
  database print a clear message and exit non-zero (`errors.DatabaseMissing`).
- `DATABASE_URL`: `sqlite://` URLs are accepted and turned into `sqlite+aiosqlite://`; any other
  scheme fails at startup. The engine is disposed on exit.
- Dependencies: `sqlmodel`, `aiosqlite` added; Core table definitions removed.
- `domain/` may not reach the gateway client or the async engine. import-linter can't forbid
  submodules of external packages (R06 review), so `domain/ruff.toml` bans
  `findhub_contract.client`, `findhub_contract.GatewayClient` and `sqlalchemy.ext.asyncio` with
  ruff TID251. A nested banned-api table replaces the parent's, so it repeats the
  `findhub_gateway` ban.

**Behaviour changes** read-only commands on a missing database; non-SQLite URL rejected; a cycle
that fails after locating stores none of its fixes. Everything else (CLI output, notifications,
stored rows) unchanged.

### R08 — Tracker services

**Must be true** one definition of "gateway usable / healthy / why skip" in `domain/health.py`
used by the heartbeat and the cycle (the test-only third variant goes). The poll cycle, the
scheduling loop and retention are separate (`services/poll_cycle.py`, `scheduler.py`,
`retention.py`); no function over the ruff limits, and the R06 ignores for them are removed. Only
the outermost loop catches `Exception`, and it logs; the one other place is the per-device
locate task (R02 isolation), which logs and records `tracker_error`. Prune catches
`SQLAlchemyError` like the cycle's save (R07 review) and runs after the cycle's write, so a prune
bug cannot cost a cycle its fixes. The `Notifier` port declares `NotificationFailed`.
**Behaviour changes** (R08 review) only for errors that are bugs: a notifier error other than
`NotificationFailed`, a non-`GatewayError` from the health probe and a non-`SQLAlchemyError` from
pruning are no longer logged and passed over; they reach the outermost handler ("cycle failed"
with a traceback, an unhealthy heartbeat ping, the next cycle on schedule), and that cycle's
remaining notifications are not sent. Logger names change from `services.service` to
`services.poll_cycle`, `.scheduler`, `.retention`. Messages, alerts, heartbeat and `CycleReport`
are otherwise unchanged.

### R09 — Tracker wiring, notifier, CLI

**Must be true** `app/wiring.py` builds engine, session factory, gateway client, heartbeat,
notifier, rules and services; only `app/` reads settings (the R06 ignore is removed). Objects
receive collaborators, never build them. `notify.py` is split per the layout (notification
content in `domain/`, `LogNotifier` in `adapters/`, the `Notifier` Protocol in `services/ports.py`
documented as the seam for a second notifier). The heartbeat is a function or a small class with
state, per rubric §2. The CLI is async throughout; formatting lives in one place
(`app/commands.py`), and commands get their client from wiring rather than importing a token
helper. Every logger uses `__name__` (`LogNotifier` and the heartbeat still use fixed names).
Tracker tests import their fakes relatively (`from .fakes import ...`, as the gateway's do since
R10) and the `sys.path` insert in `tests/conftest.py` goes. **Behaviour changes** logger names of
the notifier, the heartbeat and the cycle summary (`services.cycle_report`; the `%(name)s` in log lines);
otherwise none: CLI output tests pass unchanged.

---

## W3 — gateway

### R10 — Gateway layout

Move and split into the target layout of [findings/gateway.md](findings/gateway.md)
(`services/`, `google/`, `api/`, `app/`, `demo.py`, `errors.py`), tests mirroring it. **No logic
changes.** `push.py` splits into `services/ports.py` and `services/watchdog.py`; `utcnow` moves
out of it to one clock helper (G-06). `fake.py` splits into `demo.py` (DemoBackend) and the test
fake in `tests/fakes.py` (G-10). Ruff and import-linter on per the rollout, with the four
contracts from the findings; `auth_cli` → `google.bootstrap` and settings reads outside `app/` get
commented ignores (removed in R13 and R11).

### R11 — Gateway API and wiring

**Must be true** `app/wiring.py` builds every service from settings, including `DemoBackend` with
an injected clock and `Random` (G-10's remainder); `api.create_app(services, *,
token)` builds nothing. Routes are thin routers using `Depends`; token check in
`api/security.py`; problem rendering and exception handlers in `api/problems.py`; `errors.py`
renders nothing (G-09, rendering part). The auth state is checked in one layer, the services
(G-08). No module outside `app/` reads settings. **Behaviour changes** none: API tests and the R01
round trip pass unchanged.

### R12 — Gateway locate, push, timeouts

**Must be true** no `getattr` hook: `LocateService` reports push failures to the watchdog itself;
`google/error_map.py` only maps, without side effects (G-05, G-09). Each timeout is set once, by
the layer that owns it; the adapter's device-list timeout that never fires goes; the
fork-limit `locate_timeout` message reads the fork's own constant instead of a hard-coded "30 s"
(G-07). G-03's remainder (R11 review): wiring builds the push channel and hands it in, `GoogleBackend(session, channel)`, with a started flag behind `push_channel()`. `map_exception` fits the C901 limit and its R10 ignore is removed. G-11's small items, including unregistering the fork's receiver provider in
`FcmPushChannel.stop`. From the R03 review: a start cancelled by its timeout must not leave a
half-built fork receiver running (the channel keeps a handle it can stop), and the watchdog must
still escalate to `down` / give-up when a backend has no push channel after a failed start. From
the wave 0 live check: the watchdog waits one more check before restarting while the fork's own
supervisor is reconnecting (`supervisor_running` false for a moment), instead of restarting at once.
**Behaviour changes** the `locate_timeout` detail text when the fork's limit hits.

### R13 — Gateway host login out of the CLI

**Must be true** the fork sign-in and bootstrap steps live in `google/login.py`, with a named
timeout on every call (including the device listing), and reuse `GoogleSession`'s setup (one
connection limit). `app/auth_cli.py` only parses arguments, prints and returns exit codes. The
`auth_cli` import-linter ignore is removed. **Behaviour changes** none: `test_auth_cli.py` passes
unchanged. **Done when** also: the owner runs `findhub-auth --check` and, once, a real login with
`--reauth` on the host, and reports the result.

---

## W4 — close out

### R14 — Code leftovers, ignores, exports

The last code changes, so that R15 draws the final code once.

- From the R12 review: `google/login.py` cancels the fork's receiver setup when its
  push-receiver step times out (the R03 half-built-receiver concern, in the CLI); G-07's single
  builder for the two `locate_timeout` titles.
- G-04's leftover: the capture script still repeats the device-list request; split a
  `fetch_device_rows` out of `google/backend.py` or drop the point.
- No ruff or import-linter ignores left. Script ignores (`capture_fixtures.py`, `sync_fork.py`)
  are fixed, or recorded with the owner's approval as exemptions in `docs/code-style.md` §8.
- Each subpackage's `__init__.py` exports its public names (rubric §1), unless that adds a
  pass-through layer the reviewer rejects.

Behaviour changes allowed: the `locate_timeout` title when the fork's own guard ends the wait
(504 and `code` unchanged), from "No location reply in time" to "No location reply within 30 s",
as G-07's triage accepted; the single builder needs it.
R14 review: the login receiver concern from the R12 review was void. `asyncio.timeout` already
cancels the fork's setup in place, and the fork starts the receiver's tasks only after its last
await, so nothing is left half-built; only the comment changed.

### R15 — Architecture docs: diagrams, drift check, close out (workflow step G)

Draws the diagrams validated in `docs/arch/specs/README.md` (binding where it differs from the
four specs next to it) and closes the refactor.

- **Diagrams**: `docs/arch/overview.md` (new: O1 plus the "follow one locate" reading path);
  contract D1 and T1; tracker T1–T4; gateway D1–D5, T1, T2. Inline Mermaid in the maps, which
  are rewritten in the same change so text and diagrams agree. `docs/rewrite/repo-layout.md`
  points to `docs/arch/` for everything the maps now cover.
- **Drift check** (owner decision, 2026-12-20): `scripts/check_arch_docs.py`, run by
  `make check` as its own `arch` step. Offline, standard library only, reads Markdown and code
  as text or via `ast`. It fails when:
  - a layer diagram (tracker T1, gateway D1) misses a non-`__init__` module, names one that
    does not exist, puts one in a layer other than its subpackage, or its layer order differs
    from the package's `.importlinter`;
  - tracker T4 differs from the tables and columns in the schema snapshot;
  - a timeout name in gateway T1, D4 or D5 is not a constant or setting in the code, or its
    value differs;
  - contract T1 or gateway T2 does not list each `ProblemCode` exactly once (contract T1 also
    `unreachable` and `bad_response`).

  Diagrams carry the anchors the script reads (a fenced block's first comment line, e.g.
  `%% arch-check: tracker-layers`), so prose can change freely. Tests in `scripts/tests/` or the
  nearest existing test folder, with one failing fixture per rule. Sequence and state diagrams
  stay reviewer-checked.
- README checked; `make stats` into `docs/refactor/after.md` and a short before/after comparison
  in `baseline.md`; lessons section in `docs/orchestration.md`.
- Review: a fresh reviewer reads each diagram against the code (not against the spec) and
  checks the onboarding goal: can a newcomer follow one locate from the overview down.
- Then the owner fast-forwards `main` to `dev` and tags `refactor-v2`.

Behaviour changes allowed: none (docs, one script, one `make` step).

### R16 — Code findings from the R15 diagram review

The fresh R15 review read every diagram against the code and found six code problems. Owner
decision (2026-12-20): fix them before the tag, and bound the person steps of the login
generously rather than record an exemption.

1. `google/login.py`, `app/auth_cli.py` (medium): fork exceptions other than our own timeouts
   escape `findhub-auth` as a traceback with exit 1, the same code as a missing extra. Every fork
   exception in `prepare_fork`, `sign_in` and `finish_login` is translated once through
   `map_exception` into a `ProblemError`, so `run` exits 4 with a message (CLAUDE.md "no
   exception from the vendored code escapes"; rubric §5).
2. `google/login.py` (low): the person-bound steps (`sign_in`, `_ensure_vault_keys`) get one
   generous named bound (15 minutes each), then exit 4 with a message that says which step ran
   out of time (CLAUDE.md "no call waits without a timeout").
3. `app/wiring.py`, `app/settings.py` (low): the backend start gets its own setting,
   `push_start_timeout_s`, with today's value as default, instead of reusing
   `push_restart_timeout_s` (rubric §4).
4. `packages/tracker/.importlinter` (low): `findhub_tracker.errors` becomes the lowest layer, as
   in the gateway.
5. `services/runtime.py` `STOP_TIMEOUT_S` (low): larger than the receiver's worst-case stop
   (setup wait plus `async_stop`, `2 × RECEIVER_STOP_TIMEOUT_S`) plus the session close, so the
   close is never cut off; or one shared deadline for the whole stop.
6. `adapters/__init__.py` (low): docstring says what the package holds (an HTTP heartbeat ping
   and the log notifier; the notifier is the only port implementation).

Docs: the affected diagrams and tables (gateway D2, D5, timeouts T1; tracker T1; README
settings table) change in the same phase; `make arch` checks the names and values.

Behaviour changes allowed: `findhub-auth` exits 4 with a message where it used to crash, and
after 15 minutes in a person step; a new optional setting `PUSH_START_TIMEOUT_S`; a longer
shutdown bound.
