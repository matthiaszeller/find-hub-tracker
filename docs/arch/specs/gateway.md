# Diagram spec: gateway (`findhub_gateway`)

State: `dev` f19b3a1 (after R13). This spec says which diagrams to draw, not the diagrams.
`docs/arch/gateway.md` is stale (pre-R10): trust the code. Reader: an onboarding developer or
reviewer who knows Python/FastAPI/asyncio but not this repo or the GoogleFindMy-HA fork.

## Proposed set: 5 diagrams + 2 tables

| id | what | type | keep because |
|---|---|---|---|
| D1 | Layers and the fork door | Mermaid `flowchart TB` | the one picture of where code may live; mirrors `.importlinter` |
| D2 | Process lifecycle: build, start, serve, stop, give up | Mermaid `sequenceDiagram` | wiring + bounded start + shutdown in one; replaces separate "wiring" and "lifespan" views |
| D3 | Locate request | Mermaid `sequenceDiagram` | the hard part: coalescing, three deadlines, push proof, error path |
| D4 | Push watchdog | Mermaid `stateDiagram-v2` | escalation logic is spread over `check_once`; health status per state |
| D5 | Host login (`findhub-auth`) | Mermaid `flowchart TD` | separate process; every step has its own timeout and exit code |
| T1 | Timeout ladder | Markdown table | "which timeout fires first" is a comparison of numbers, not a flow |
| T2 | Where each problem code is born | Markdown table | error mapping as a flowchart is a hairball; a first-match table *is* the code's shape |

Dropped: a separate error-mapping flowchart (the path is an `alt` in D3, the rules are T2);
a separate wiring object graph (the `create` messages at the top of D2 show who holds whom).
All Mermaid in Markdown: renders on GitHub, diffable, no build step.

## D1 — Layers and the fork door

**Questions.** Where does new code go? Who may import the fork, FastAPI, settings? Why does
`google/` import `services/` (not the reverse)? Which module is each console script? Where is
the GPL `_vendor/` reached, and how (no static import)?

**Elements.** Rows = the four layers of `.importlinter`, top to bottom: `app` | `api`,
`google`, `demo` | `services` | `errors`, `clock`. Inside `app`: `server` (findhub-gateway),
`auth_cli` (findhub-auth), `wiring`, `settings`. Inside `google`: `bootstrap` only (the door).
External: `_vendor/gfmy` (fork), `fastapi`, `uvicorn`. `findhub_contract` is a caption ("every
layer imports it; see contract diagram"), not a node with seven edges.

**Edges** (sketch): grimp's direct imports collapsed to the nodes above, unlabelled except
`google→services` / `demo→services` ("implements `Backend`, `PushChannel`": the ports point
inward) and `bootstrap -.-> _vendor` ("importlib, `sys.modules`"). A caption names the five
contracts; forbidden edges are not drawn.

**Granularity.** Subpackage boxes; a module gets its own node only if a contract or an entry
point names it. **Not shown:** `google/` modules other than `bootstrap` (D2/D3 show them at
runtime), `__init__` re-exports, tests, scripts (`sync_fork.py`, `capture_fixtures.py`: dev tools,
one caption line), third parties other than the three above. **Budget** ≤ 16 nodes, ≤ 20 edges.

```text
SKETCH
flowchart TB
  subgraph app; server; auth_cli; wiring; settings; end
  subgraph L2[api | google | demo]; api; subgraph google; bootstrap; end; demo; end
  subgraph services; end
  subgraph L4[errors | clock]; errors; clock; end
  server-->api & wiring & settings ; wiring-->google & demo & services & clock & settings
  auth_cli-->google & errors ; api-->services & errors
  google-->|implements Backend, PushChannel|services ; demo-->|implements Backend|services
  google-->errors ; services-->errors & clock ; bootstrap-.->|importlib|vendor[(_vendor/gfmy)]
  api-->fastapi ; server-->uvicorn
```

## D2 — Process lifecycle

**Questions.** What does `wiring` build, and what does each object receive? What happens if
Google login is missing or the backend start hangs? Does the gateway exit, and when? What does
shutdown wait for, and how long? How does `GATEWAY_BACKEND=fake` differ?

**Participants (≤ 8):** `server.main`, `wiring`, `api lifespan`, `GatewayServices.running`,
`GoogleBackend`, `FcmPushChannel` (+`GoogleSession` folded in as a note), `PushWatchdog`,
`fork` (opaque).

**Messages** (sketch below): build (`create` messages carry constructor arguments, which is the
object graph: the watchdog gets the `backend.push_channel` *getter*, the locator gets the watchdog
as `push`); bounded start with its `alt`s; watchdog first check + task; stop; give-up via SIGTERM.

**Granularity.** One message per await that has a bound or a failure policy; timeout names on the
message, values in T1. **Not shown:** the fork's receiver internals, logging setup, FastAPI
router registration, the token-cache file format. **Budget** ≤ 8 participants, ≤ 25 messages,
2 `alt` blocks.

```text
SKETCH
server->>wiring: build_services(GatewaySettings(), on_give_up=give_up)
wiring: create GoogleSession(secrets_path) · FcmPushChannel(session) · GoogleBackend(session, channel)
        · PushWatchdog(backend.push_channel, timings, on_give_up) · DeviceCatalog · LocateService(push=watchdog)
        alt GATEWAY_BACKEND=fake: DemoBackend(now, rng), always-healthy push
server->>uvicorn: run(create_app(services, token))   # create_app builds nothing
lifespan->>running: services.running()
  Note: timeout(start_timeout_s ← push_restart_timeout_s)
  running->>Backend: start(): read secrets.json once
    alt auth != ok: log, return (no channel offered -> watchdog idles, health down)
    else: offer channel; channel.start -> session.open (fork load in thread, cache, http)
          -> fork _setup_fcm_receiver (shielded) -> register ReceiverProxy as provider
  failure or timeout: logged, never raised
  running->>Watchdog: check_once(); create_task(run)   ... serve (D3, D4) ...
Watchdog-->>server: on_give_up() -> SIGTERM self -> uvicorn shutdown -> compose restarts
running->>Watchdog: cancel; running->>Backend: stop() ≤ STOP_TIMEOUT_S
  Backend->>Channel: stop: finish half-built setup, unregister provider, receiver stop ≤ RECEIVER_STOP_TIMEOUT_S
  Backend->>Session: close
```

## D3 — Locate request

**Questions.** What happens when two callers locate the same device? Which deadline fires
first, and what does each 504 say? What happens to the shared work when callers give up? How
does the gateway know a push arrived (empty result vs timeout)? How does a fork exception become
a problem response, and when does it lower the auth state or wake the watchdog?

**Participants (8):** `Caller A`, `Caller B` (the HTTP route folded in: "route: parse, call,
return"), `LocateService`, `DeviceCatalog`, `PushWatchdog` (as `PushStatus`), `GoogleBackend`,
`ReceiverProxy`, `fork + Google` (one opaque box).

**Granularity.** One lifeline per object that owns a decision; fork + Google as one box labelled
with the fork entry point `google/` calls. A note on `ReceiverProxy`: its push-seen flag is only
right because coalescing allows one locate per device. **Not shown:** Nova/Spot protocol,
protobuf decode, decryption, `mapping.py` field mapping, bearer-token check (T2 row). **Budget**
≤ 8 participants, ≤ 25 messages, ≤ 3 `alt`/`opt`.

```text
SKETCH
A->>LS: locate(id, timeout_s=65)
LS->>Catalog: get(id)   # auth != ok -> auth_required; miss -> one refresh -> device_not_found;
                        # list bounded by devices_timeout_s
LS->>WD: is_ready()?    # no -> push_unavailable
LS: create shared task, waiters=1; A waits shield(task) ≤ its timeout_s
B->>LS: locate(id, timeout_s=20)   # joins the task, waiters=2, own deadline
task: timeout(MAX_LOCATE_TIMEOUT_S) + semaphore(max_concurrent_locates)  # queueing counts for A, B
task->>Backend: locate(id, name) -> Proxy.begin(id)
Backend->>Fork: get_location_data_for_device(...)  # Nova request; waits ≤ LOCATION_REQUEST_TIMEOUT_S
Fork-->>Proxy: FCM push (marks seen) ; Fork-->>Backend: rows
alt rows empty: seen -> [] (200) | not seen -> locate_timeout "no push within <fork const> s"
alt exception: map_exception -> ProblemError (+ auth lowered); push_unavailable -> WD.report_failure()
B: deadline expires -> 504 "within 20 s", waiters=1, task continues
LS-->>A: 200 LocateResult (deduplicated, newest first)
opt last waiter leaves -> task.cancel()
```

## T1 — Timeout ladder (beside D3)

Columns: name · default · owner (`file`) · bounds · on expiry. Rows, ordered by scope: caller
`timeout_s` (contract `DEFAULT_LOCATE_TIMEOUT_S` 65, 5–120; `services/locate.py`; 504 with its own
value) · `MAX_LOCATE_TIMEOUT_S` 120 (contract; shared task; 504) · fork `LOCATION_REQUEST_TIMEOUT_S`
30 (`_vendor/.../const.py`, read by `google/backend.py`; 504 fork-limit text) · `devices_timeout_s`
60 (settings; `services/devices.py`; 502 `upstream_error`) · start bound = `push_restart_timeout_s`
30 (settings via `wiring`; `services/runtime.py`; logged, watchdog takes over) ·
`push_restart_timeout_s` 30 (`services/watchdog.py`) · `STOP_TIMEOUT_S` 10 (`services/runtime.py`) ·
`RECEIVER_STOP_TIMEOUT_S` 5 (`google/fcm.py`). Watchdog intervals live in D4, login timeouts in D5;
the client-side HTTP timeout is the contract diagram's (link, no row). One sentence under the
table: with defaults, the fork's 30 s fires before the caller's 65 s.

## T2 — Where each problem code is born (beside D3)

One row per `ProblemCode` (9): code · HTTP (from contract `PROBLEM_STATUS`, linked, not
restated as truth) · raised in (`file:function`) · trigger · side effect. E.g. `auth_required`:
`services/devices.py` `DeviceCatalog.list` (auth ≠ ok) and `google/error_map.py` (`*AuthPermanent*`,
`InvalidAasToken`, `SharedKeyMissing` → lowers auth to revoked/incomplete);
`push_unavailable`: `LocateService.locate` (not ready), `GoogleBackend.locate` (not started),
`error_map` (`no_fcm_token` stage, missing provider) → wakes watchdog; `internal_error`:
`api/problems.py` catch-all + unmapped fork exception (logged). Meaning and tracker reaction stay
in `gateway-api.md` (link, no copy). The fork's exception classes appear by name only.

## D4 — Push watchdog

**Questions.** When is a locate refused with `push_unavailable`? What do health `ok` /
`degraded` / `down` mean in terms of the channel? How long until nudge, restart, exit? Why does a
one-check supervisor blip not restart? What happens to the watchdog when auth is bad or lost?

**States (≤ 7):** `NoChannel` (`push_channel()` is `None`: auth not ok, or start not begun),
`Grace` (never healthy, within `push_startup_grace_s`), `Healthy`, `Unhealthy` (nudges once
`age ≥ push_nudge_after_s`), `Restarting` (transient, bounded by `push_restart_timeout_s`),
`GaveUp`. Each state carries a note: health status and `is_ready`.

**Transitions** (sketch): guards use `WatchdogTimings` field names. Notes carry what is not a
transition: checks run every `check_interval_s` or at once on `report_failure` (D3); `age` counts
from the first unhealthy check, grace included; backoff `RESTART_BACKOFF_START_S` ×2 up to
`restart_backoff_max_s`, reset by `healthy`; `on_give_up` continues in D2.

**Not shown:** the fork's own supervisor/reconnect loop (only its `supervisor_running` and
`healthy` bits), `PushSnapshot` fields beyond those two, `last_message_at` arithmetic. **Budget**
≤ 7 states, ≤ 14 transitions.

```text
SKETCH
stateDiagram-v2
  [*] --> NoChannel
  NoChannel --> Grace: channel offered
  Grace --> Healthy: healthy
  Grace --> Unhealthy: startup_grace_s elapsed
  Healthy --> Unhealthy: !healthy
  Unhealthy --> Healthy: healthy
  Unhealthy --> Restarting: age ≥ restart_after_s ∨ supervisor down ×2, backoff elapsed
  Restarting --> Unhealthy: restart() ≤ restart_timeout_s (failure logged)
  Unhealthy --> GaveUp: age ≥ exit_after_s / on_give_up()
  Healthy --> NoChannel: auth lowered (revoked/incomplete)
  note right of Healthy: health ok · is_ready
  note right of NoChannel: degraded (auth ok) · down (auth not ok)
```

## D5 — Host login (`findhub-auth`)

**Questions.** What does `findhub-auth` do, step by step, and which steps wait for a person?
Which step timed out, and with what exit code? Why must the gateway be restarted afterwards?

**Elements.** The steps of `app/auth_cli.py` (arguments, exit codes) and `google/login.py`
(fork steps), each node labelled with its timeout constant; steps that wait for a person get one
`classDef` (no timeout by design). Failure edges go to the exit-code node they produce. A dashed
edge to "gateway reads it once at start (D2)" answers the restart question.

**Not shown:** Selenium/Chrome driving, gpsoauth exchange, token-cache keys, the fork's CLI
logging setup. **Budget** ≤ 14 nodes.

```text
SKETCH  flowchart TD
check{--check?} -->|yes| read[read_auth_state] --> exit02([exit 0 ok / 2 incomplete])
check -->|no| extra{selenium + uc importable?} -->|no| exit1([exit 1])
extra --> prep[prepare_fork] --> signin[sign_in: browser; --reauth restores tokens on failure]:::person
signin --> aas[AAS token ≤ TOKEN_TIMEOUT_S] --> vault[vault keys, may reopen browser]:::person
vault --> adm[ADM token ≤ CACHE_TIMEOUT_S] --> rcv[push receiver ≤ PUSH_RECEIVER_TIMEOUT_S]
rcv --> reg[push registration ≤ PUSH_REGISTRATION_TIMEOUT_S] --> list[device list ≤ DEVICE_LIST_TIMEOUT_S]
list --> stop[always: stop receiver ≤ RECEIVER_STOP_TIMEOUT_S, close cache] --> read
aas & adm & rcv & reg & list -.->|ProblemError| exit4([exit 4])
read -.-> secrets[(secrets.json)] -.->|read once at start| gw[gateway D2]
```

## Upkeep and placement

- **Where:** sections of `docs/arch/gateway.md`, which R14 rewrites anyway (rubric §6 names it the
  map). Each diagram heads with "Derived from: <files>" and the commit it was checked at.
- **Links, no duplication:** the overview shows the gateway as one box with two entry points
  (`findhub-gateway`, `findhub-auth`) and the `secrets.json` volume; D1 uses those same node
  names. Contract models, `ProblemCode`, `PROBLEM_STATUS`, locate-timeout constants and the
  client are the contract diagram's; gateway diagrams name them and link.
- **Automatic checks** (one script, e.g. `scripts/check_arch_docs.py`, ≤ 100 lines): D1 edges
  equal grimp's collapsed edges and its layer rows equal `.importlinter`; every `NAME` with a value
  in T1/D4/D5 exists with that value (module constants, `GatewaySettings.model_fields` defaults,
  contract constants, the fork's `LOCATION_REQUEST_TIMEOUT_S`); T2 has each `ProblemCode` once.
  D2/D3 sequences stay hand-checked by the phase reviewer when `services/` or `google/` change.

## Open questions for the owner

1. **Run the drift check in `make check`, or only on demand?** Recommend `make check`: silent
   drift is what made the current map stale; the script is small and offline.
2. **Hand-written D1 plus check, or generated D1?** Recommend hand-written: generated Mermaid
   loses the layer ordering that makes it readable; the check catches drift.
3. **Write now or with R14?** R14 still changes `google/login.py` (cancel receiver setup) and the
   `locate_timeout` titles. Recommend D1–D4/T1/T2 now, D5 and the final pass in R14.
4. **Show surprises as-is?** E.g. the start bound reuses `push_restart_timeout_s`; the watchdog
   idles (no give-up) while auth is bad. Recommend yes, labelled plainly: diagrams describe, and
   R14's reviewer decides whether they are findings.
