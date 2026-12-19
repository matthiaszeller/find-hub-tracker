# Rewrite — implementation plan

Authoritative for every phase. Read with [repo-layout.md](repo-layout.md),
[gateway-api.md](gateway-api.md) and [orchestration.md](../orchestration.md).
Fork paths are relative to the fork's `custom_components/googlefindmy/` at tag
`1.11.0`; line numbers were read there. Target: **Python 3.15** everywhere.

## How binding is this plan

Each phase mixes three kinds of statement:

- **Binding:** stop and report if wrong; never change silently. The phase's
  **Interfaces** block (names, signatures, fields: other phases and packages build on
  them), observable HTTP behaviour (routes, problem codes, status codes, health
  semantics, the P7 error table), the `CLAUDE.md` invariants, the P5 copy rules, and
  fork seam *names*. Line numbers are hints; symbol names are authoritative.
- **Default:** the phase's **Decisions** and anything describing *how* (data
  structures, private helpers, library options, wording, output layout). Follow them
  unless there is a concrete reason not to: a bug, a deprecation, a simpler design that
  meets the same "Done when". Every deviation goes in the report under **Deviations**
  with its reason.
- **Free:** everything the phase does not mention.

Ideas beyond the phase (better designs, problems in later phases, plan errors) go in
the report under **Suggestions** and are not implemented. The architect decides.

**The plan stays current.** When the architect accepts a deviation or suggestion that a
later phase reads, the architect edits this file in the same `phase N` commit, so the
next implementer never works from a stale interface.

## Rules for every phase

- One phase per fresh `implementer` (or `chore`) context. Read this file, the docs
  above and only the files the phase names. Do not read the fork whole.
- Files: the phase's list plus their tests. Small supporting edits are fine when
  reported: `pyproject.toml` deps, `conftest.py`, shared test helpers.
- Done = the phase's "Done when" passes **and** `make check` is green. The
  architect commits once per phase after review (`phase N: <goal>`); implementers never commit.
- Risk **high** = Opus reviews the full diff before the commit; **low** = Opus
  reads the report and the diff summary.
- Keep `CLAUDE.md` invariants. No network in tests: each package's
  `tests/conftest.py` (created in P1/P2/P9) has an autouse fixture that patches
  `socket.socket.connect` to raise for any non-loopback `AF_INET`/`AF_INET6` address.
- Times are aware UTC `datetime`s everywhere in code; naive datetimes are a bug.
- Parallel phases run in separate worktrees (`isolation: "worktree"`); merge one at
  a time and re-run `uv lock` + `make check` after each merge. P3 and P4 both edit
  `api.py`: expect a small merge, or run them one after the other.
  - The harness cuts agent worktrees from `main` (the pre-rewrite code), not `rewrite`.
    The implementer's first step is `git reset --hard <tip of rewrite>` in its own
    worktree and a check that `git log -1` shows that commit; the task names the commit.
  - Merge by committing in the worktree (`phase N: <goal>`), rebasing onto `rewrite` and
    fast-forwarding, so history stays one commit per phase; then remove the worktree
    and its branch.
  - On the dev machine the repo is on an NTFS (fuseblk) mount where every file is owned
    by root; git works in agent worktrees only because `~/.gitconfig` has
    `safe.directory = <repo>/.claude/worktrees/*`. Elsewhere this is not needed.

## Phase map

| #  | Phase                                                                                             | Assignee    | Risk | Depends on | Parallel with      |
|----|---------------------------------------------------------------------------------------------------|-------------|------|------------|--------------------|
| 0  | Skeleton (branch `rewrite`, workspace, Python 3.15, tooling, CI, agents)                          | —           | —    | **done**   | —                  |
| 1  | Contract: models + client                                                                         | implementer | low  | 0          | 5                  |
| 2  | Gateway skeleton: settings, errors, FakeGoogle, devices, API                                      | implementer | low  | 1          | 5, tracker track   |
| 3  | Gateway LocateService: coalescing, cap, timeouts                                                  | implementer | high | 2          | 4, 5               |
| 4  | Push watchdog + health composition                                                                | implementer | high | 2          | 3, 5               |
| 5  | Vendoring: `sync_fork.py`, `_vendor/gfmy` @1.11.0, bootstrap, deps, integrity + 3.15 import tests | implementer | high | 0          | 1–4, tracker track |
| 6  | Google adapter A: session/cache, auth state, devices                                              | implementer | high | 2, 5       | 3, 4               |
| 7  | Google adapter B: FCM channel, locate, error mapping, wiring                                      | implementer | high | 3, 4, 6    | tracker track      |
| 8  | Host auth CLI `findhub-auth`                                                                      | implementer | high | 6          | 7                  |
| 9  | Tracker domain + rules (pure)                                                                     | implementer | low  | 1          | gateway track      |
| 10 | Tracker store (SQLAlchemy Core)                                                                   | implementer | low  | 9          | 11                 |
| 11 | Tracker settings, source, notifier, heartbeat                                                     | implementer | low  | 9          | 10                 |
| 12 | Tracker service loop                                                                              | implementer | high | 10, 11     | gateway track      |
| 13 | Tracker CLI                                                                                       | implementer | low  | 12         | gateway track      |
| 14 | Dockerfiles, compose, `.env.example`, README                                                      | chore       | low  | 7, 8, 13   | —                  |

Two tracks after P1: gateway (2→3/4, 5→6→7/8) and tracker (9→10/11→12→13).

**Status.** Done: P0; P1 (`bb0c213`); P5 (`ffc8ff2`); P9 (`873e4c8`); P2 (`6108ed7`); P6 (`3175c2c`); P10 (`d996629`); P11 (`5d53498`); P4 (`58922e2`);
P3 (`6267c1c`); P12 (`70fdec8`); P8 (`3dfae0e`); P7 (`deed58d`); P13 (`6a4ad21`); P14 (commit "phase 14: containers and docs"). All phases done.

---

## P1 — Contract

**Goal.** `findhub_contract` models and async client exactly as gateway-api.md (the three
contract decisions below are already written into gateway-api.md).

**Files.** `packages/contract/src/findhub_contract/{__init__,models,client,errors}.py`,
`packages/contract/tests/{conftest,test_models,test_client}.py`.

**Interfaces.**

```python
# models.py — all models: ConfigDict(extra="ignore", frozen=True)
UtcDateTime = Annotated[datetime, AfterValidator(_require_aware_to_utc),
                        PlainSerializer(_iso_z, return_type=str)]   # "2026-12-19T14:03:22Z", seconds precision

class _OpenEnum(StrEnum):            # _missing_ returns cls("unknown"): unknown values never fail
class HealthStatus(_OpenEnum): OK="ok"; DEGRADED="degraded"; DOWN="down"; UNKNOWN="unknown"
class AuthState(_OpenEnum): OK="ok"; MISSING="missing"; INCOMPLETE="incomplete"; REVOKED="revoked"; UNKNOWN="unknown"
class ReportSource(_OpenEnum): OWN="own"; NETWORK="network"; UNKNOWN="unknown"
class ReportStatus(_OpenEnum): LAST_KNOWN="last_known"; CROWDSOURCED="crowdsourced"; AGGREGATED="aggregated"; SEMANTIC="semantic"; UNKNOWN="unknown"
class ProblemCode(StrEnum): UNAUTHORIZED="unauthorized"; DEVICE_NOT_FOUND="device_not_found"; INVALID_REQUEST="invalid_request"
    UPSTREAM_ERROR="upstream_error"; AUTH_REQUIRED="auth_required"; PUSH_UNAVAILABLE="push_unavailable"
    LOCATE_TIMEOUT="locate_timeout"; DECRYPT_FAILED="decrypt_failed"; INTERNAL_ERROR="internal_error"
PROBLEM_STATUS: Final[Mapping[ProblemCode, int]]   # the HTTP column of gateway-api.md "Errors"
PROBLEM_TYPE_BASE: Final = "https://findhub.local/problems/"

class Device(BaseModel): id: str; name: str; type: str = "unknown"   # free string, see gateway-api.md
    manufacturer: str | None = None; model: str | None = None; image_url: str | None = None
    paired_at: UtcDateTime | None = None
class DeviceList(BaseModel): devices: list[Device]
DEFAULT_LOCATE_TIMEOUT_S: Final = 65; MIN_LOCATE_TIMEOUT_S: Final = 5; MAX_LOCATE_TIMEOUT_S: Final = 120   # exported
class LocateRequest(BaseModel): timeout_s: int = Field(default=DEFAULT_LOCATE_TIMEOUT_S, ge=MIN_..., le=MAX_...)
class LocationReport(BaseModel): observed_at: UtcDateTime; latitude: float | None; longitude: float | None
    altitude_m: float | None = None; accuracy_m: float | None = None
    source: ReportSource; status: ReportStatus; semantic_label: str | None = None
    battery_pct: int | None = Field(default=None, ge=0, le=100)
class LocateResult(BaseModel): device_id: str; requested_at: UtcDateTime; completed_at: UtcDateTime
    reports: list[LocationReport]            # newest first
class AuthHealth(BaseModel): state: AuthState
class PushHealth(BaseModel): connected: bool; last_message_at: UtcDateTime | None = None; restarts: int = 0
class Health(BaseModel): status: HealthStatus; version: str; auth: AuthHealth; push: PushHealth
class Problem(BaseModel): type: str; title: str; status: int; code: str; detail: str | None = None

# errors.py
class GatewayError(Exception):   # .code: str, .status: int | None, .title: str, .detail: str | None
class Unauthorized, DeviceNotFound, InvalidRequest, UpstreamError, AuthRequired, PushUnavailable,
      LocateTimeout, DecryptFailed, InternalError (GatewayError)   # one per ProblemCode
UNREACHABLE_CODE: Final = "unreachable"   # exported; client-side only, never a ProblemCode
class GatewayUnreachable(GatewayError)   # code UNREACHABLE_CODE: transport error, client timeout, non-problem body
def error_from_problem(p: Problem) -> GatewayError      # unknown code -> plain GatewayError

# client.py
DEFAULT_REQUEST_TIMEOUT_S: Final = 10.0   # exported; locate read timeout = timeout_s + 10 s margin
class GatewayClient:
    def __init__(self, base_url: str, *, token: str | None = None, request_timeout_s: float = DEFAULT_REQUEST_TIMEOUT_S,
                 transport: httpx.AsyncBaseTransport | None = None) -> None
    async def __aenter__(self) -> Self; async def __aexit__(self, *exc: object) -> None; async def aclose(self) -> None
    async def health(self) -> Health                    # parses body on 200 AND 503
    async def devices(self, *, refresh: bool = False) -> list[Device]
    async def locate(self, device_id: str, *, timeout_s: int | None = None) -> LocateResult
        # HTTP read timeout = (timeout_s or 65) + 10 s
```

**Decisions.**
- Default `timeout_s` is **65**, not 45: the fork's own outer guard is
  `POLL_DEVICE_OUTER_TIMEOUT_S = 30 + 30 + 5` (`const.py:1245`); 45 would cut off
  slow but successful locates.
- `GET /v1/health` is **exempt** from `GATEWAY_TOKEN` (Docker healthcheck).
- `source` gains `unknown` (open-enum fallback, never emitted).
- `device_id` path segments are URL-quoted by the client.

**Done when.** Tests with `httpx.MockTransport` cover: every ProblemCode maps to its
exception class; 503 health body parsed; unknown enum values parse to `unknown`;
unknown fields ignored; naive datetime rejected; serialization emits `...Z`;
connect error -> `GatewayUnreachable`; bearer header sent when token set.

**Out of scope.** Retries, caching, sync client.

---

## P2 — Gateway skeleton with FakeGoogle

**Goal.** Running FastAPI app on fakes: health (static push state for now), devices
with cache, problem+json errors, bearer auth. No vendored code.

**Files.** `packages/gateway/src/findhub_gateway/{settings,errors,backend,fake,devices,api,server,push}.py`
(`push.py`: only `PushSnapshot` and `PushChannel` from P4's interface block; P4 adds the watchdog),
`packages/gateway/tests/{conftest,test_api_devices,test_api_auth,test_devices_cache,test_errors}.py`,
`packages/gateway/pyproject.toml` (script `findhub-gateway = "findhub_gateway.server:main"`).

**Interfaces.**

```python
# settings.py  (pydantic-settings, no prefix, env names exactly as below)
class GatewaySettings(BaseSettings):
    secrets_path: Path = Path("/data/secrets/secrets.json")      # SECRETS_PATH
    gateway_host: str = "0.0.0.0"; gateway_port: int = 8080      # GATEWAY_HOST, GATEWAY_PORT
    gateway_token: SecretStr | None = None                       # GATEWAY_TOKEN
    gateway_backend: Literal["google", "fake"] = "google"        # GATEWAY_BACKEND
    max_concurrent_locates: int = 4                              # MAX_CONCURRENT_LOCATES
    device_cache_ttl_s: float = 300; devices_timeout_s: float = 60   # DEVICE_CACHE_TTL_S, DEVICES_TIMEOUT_S
    push_check_interval_s: float = 15; push_startup_grace_s: float = 60
    push_nudge_after_s: float = 60; push_restart_after_s: float = 180; push_restart_timeout_s: float = 30
    push_restart_backoff_max_s: float = 600; push_exit_after_s: float = 900   # PUSH_* (P4)
    log_level: str = "INFO"; fork_log_level: str = "WARNING"     # LOG_LEVEL, FORK_LOG_LEVEL

# errors.py
class GatewayError(Exception):
    def __init__(self, code: ProblemCode, detail: str | None = None, *, title: str | None = None) -> None
def problem_response(err: GatewayError) -> JSONResponse    # media type application/problem+json

# backend.py — the seam between API logic and Google (fake or real)
class Backend(Protocol):
    async def start(self) -> None
    async def stop(self) -> None
    def auth_state(self) -> AuthState
    def push_channel(self) -> PushChannel | None          # None while auth is not ok (types in push.py, see P4)
    async def list_devices(self) -> list[Device]          # raises GatewayError only
    async def locate(self, device_id: str, name: str) -> list[LocationReport]   # raises GatewayError only; unbounded

# fake.py
class FakeGoogle(Backend):  # scriptable: devices, reports per id, delay_s per id, error per id,
                            # auth_state, call counters; demo() builds 2 random-walk devices
class FakePushChannel:      # settable healthy / supervisor_running / seconds_since_activity; counts nudges, restarts

# devices.py
class DeviceCatalog:
    def __init__(self, backend: Backend, *, ttl_s: float, timeout_s: float,
                 clock: Callable[[], float] = time.monotonic) -> None
    async def list(self, *, refresh: bool = False) -> list[Device]   # single-flight refresh (asyncio.Lock)
    async def get(self, device_id: str) -> Device    # miss -> one forced refresh -> DEVICE_NOT_FOUND

# api.py
def create_app(settings: GatewaySettings, backend: Backend) -> FastAPI
# server.py
def build_backend(settings: GatewaySettings) -> Backend   # "fake" -> FakeGoogle.demo(); "google" -> P7
def main() -> None                                        # logging setup, uvicorn.run(create_app(...))
```

**Decisions.**
- Routes under `/v1`: `GET /health`, `GET /devices?refresh=`, `POST /devices/{device_id}/locate`
  (P3 fills locate; here it returns 500 `internal_error` "not implemented"). `/openapi.json` stays public.
- Auth: a router dependency compares `Authorization: Bearer` with `secrets.compare_digest`;
  `/v1/health` exempt. Missing/wrong -> 401 `unauthorized`.
- Handlers: `GatewayError` -> problem; `RequestValidationError` -> 422 `invalid_request`;
  any other `Exception` -> 500 `internal_error`, logged with traceback, never the body.
- Devices: auth state not ok -> 503 `auth_required` before calling the backend; the
  backend call is wrapped in `asyncio.timeout(devices_timeout_s)` -> `upstream_error`.
- Lifespan: `await backend.start()`; on shutdown `await backend.stop()` (bounded 10 s).
- Health here: `status = ok` iff auth ok, else `down`; push fields from the channel
  snapshot if any. P4 replaces the composition.

**Done when.** `make check`; tests via `httpx.AsyncClient(transport=ASGITransport(app))`:
devices cached for TTL and `refresh=true` bypasses; 401/200 with token; health public;
422 shape; unexpected exception -> 500 problem with `code`; `auth_required` when
`FakeGoogle.auth_state` is `revoked`.

**Out of scope.** Locate logic, watchdog, anything under `google/`.

---

## P3 — LocateService

**Goal.** `POST /v1/devices/{id}/locate` complete against FakeGoogle.

**Files.** `findhub_gateway/locate.py`, `api.py` (route), `tests/test_locate_service.py`, `tests/test_api_locate.py`.

**Interfaces.**

```python
class LocateService:
    def __init__(self, backend: Backend, catalog: DeviceCatalog, *, max_concurrent: int,
                 push_ready: Callable[[], bool], now: Callable[[], datetime] = utcnow) -> None
    async def locate(self, device_id: str, timeout_s: int) -> LocateResult
    def in_flight(self) -> int
```

**Decisions.**
- Order of checks: auth not ok -> `auth_required`; `catalog.get` (404); `push_ready()`
  false -> `push_unavailable`; then coalesce.
- Coalescing: `self._inflight: dict[str, asyncio.Task[list[LocationReport]]]`. The
  first caller creates `asyncio.create_task(self._run(device, deadline))` and removes
  the entry in a done-callback. Every caller (creator included) awaits
  `asyncio.shield(task)` inside `asyncio.timeout(own timeout_s)`; on expiry ->
  `locate_timeout` for that caller only. The task itself runs under the creator's
  deadline: `async with asyncio.timeout_at(deadline): async with self._sem: return await
  backend.locate(...)` — queue time counts; on expiry the task raises `locate_timeout`.
  No call is ever unbounded. Exceptions are retrieved in the done-callback (no
  "never retrieved" warnings).
- Concurrency cap: one `asyncio.Semaphore(max_concurrent)` around `backend.locate` only.
- `requested_at` = when this caller's request arrived; `completed_at` = when it got its
  result. Reports sorted newest first; exact duplicates dropped.
- No retries.

**Done when.** Tests (FakeGoogle with delays): 5 concurrent calls for one device ->
backend called once, all get the same reports; 6 devices with cap 2 -> max observed
concurrency 2; queued call times out -> 504 problem; joiner with shorter timeout times out
while creator succeeds; backend `GatewayError` propagates as its problem; unknown device
404; push not ready 503; `in_flight()` returns 0 after all.

**Out of scope.** Real Google; health composition.

---

## P4 — Push watchdog and health

**Goal.** Generic watchdog over a `PushChannel`; `/v1/health` composed per gateway-api.md.

**Files.** `findhub_gateway/push.py` (add `PushWatchdog`; `PushSnapshot`/`PushChannel` exist from P2), `findhub_gateway/health.py`, `api.py` (lifespan starts
watchdog task; health route), `server.py` (give-up handler), `tests/test_push_watchdog.py`,
`tests/test_api_health.py`.

**Interfaces.**

```python
@dataclass(frozen=True)
class PushSnapshot: healthy: bool; supervisor_running: bool; seconds_since_activity: float | None

class PushChannel(Protocol):
    def snapshot(self) -> PushSnapshot
    def nudge(self) -> None
    async def restart(self) -> None          # stop + start; may raise; bounded by caller

class PushWatchdog:
    def __init__(self, channel_getter: Callable[[], PushChannel | None], settings: GatewaySettings, *,
                 on_give_up: Callable[[], None], mono: Callable[[], float] = time.monotonic,
                 wall: Callable[[], datetime] = utcnow) -> None
    async def run(self) -> None              # loop: check_once(); sleep(push_check_interval_s)
    async def check_once(self) -> None
    def report_failure(self) -> None         # called by adapter on no_fcm_token etc.; next check runs now
    def is_ready(self) -> bool               # == last snapshot healthy
    def push_health(self) -> PushHealth
    def status(self) -> HealthStatus         # push part only

def compose_health(auth: AuthState, watchdog: PushWatchdog | None, version: str) -> Health
```

**Decisions (FCM watchdog).**
- Signal: `PushSnapshot` (P7 fills it from `FcmReceiverHA.get_health_snapshots()[""]`,
  `fcm_receiver_ha.py:1070`: `healthy = supervisor_running and client_ready and activity
  fresh <= 90 s`). Locate-path signal: `report_failure()`.
- Each check: healthy -> `unhealthy_since=None`, reset backoff. Unhealthy -> start the
  episode clock, then by episode age:
  `>= push_nudge_after_s (60)` -> `channel.nudge()` every check;
  `supervisor_running is False` or `>= push_restart_after_s (180)` -> full
  `restart()` under `asyncio.timeout(push_restart_timeout_s)` (30), `restarts += 1`, next full restart not
  before backoff 30 s doubling to `push_restart_backoff_max_s (600)`; a failing restart
  is logged and counts as an attempt;
  `>= push_exit_after_s (900)` -> log ERROR, call `on_give_up()` once.
- Startup grace: until the first healthy snapshot, and for `push_startup_grace_s` after the
  first check, no nudge or restart (the listener may still be starting after `backend.start()`).
  The episode clock still starts at the first unhealthy check. Never applies again once healthy.
- `on_give_up` (server.py): `os.kill(os.getpid(), signal.SIGTERM)`; uvicorn exits and
  compose `restart: unless-stopped` restarts the container. Reason: plain Docker never
  restarts a merely *unhealthy* container (the repo-layout claim is wrong; P14 fixes the doc).
- `last_message_at = wall() - seconds_since_activity` (None if unknown); `connected = healthy`.
- Status: auth not ok -> `down`. Else push healthy -> `ok`; unhealthy (including the
  first `push_startup_grace_s` before the first healthy snapshot) -> `degraded`;
  give-up reached -> `down`. HTTP 200 only for `ok`. No channel (auth not ok) -> `down`.
- `LocateService.push_ready` = `watchdog.is_ready`.

**Done when.** Tests with `FakePushChannel` + fake monotonic clock drive `check_once()`:
nudge at 60 s, restart at 180 s, backoff doubles and caps, supervisor death restarts at
once, give-up fires exactly once at 900 s, recovery resets; health JSON matches the
gateway-api.md example shape; 503 when degraded; `restarts` counted.

**Out of scope.** FCM itself.

---

## P5 — Vendoring, bootstrap, 3.15 import check

**Goal.** `_vendor/gfmy/` = fork tag **`1.11.0`** (commit `08bfee6974a876749973d7c6b3cb02eb00fee492`),
copied unchanged by a script that proves the import closure; the copy is loaded the way
the fork's standalone CLI loads it and imports cleanly on Python 3.15.

**Files.** `packages/gateway/scripts/sync_fork.py`, `packages/gateway/src/findhub_gateway/_vendor/gfmy/**`
(generated), `.../_vendor/gfmy/UPSTREAM.md` (generated), `findhub_gateway/google/{__init__,bootstrap}.py`,
`packages/gateway/tests/{test_sync_fork,test_vendor_integrity}.py`,
`packages/gateway/tests/google/{conftest,test_vendor_imports}.py`,
`packages/gateway/pyproject.toml` (deps), root `pyproject.toml` (mypy override, pytest filterwarnings).

**Copy rules (exact).** From `custom_components/googlefindmy/` copy `*.py` only:
- Whole dirs: `Auth/`, `NovaApi/`, `SpotApi/`, `FMDNCrypto/`, `KeyBackup/`, `ProtoDecoders/`.
- Excluded inside them: `NovaApi/ExecuteAction/PlaySound/`, `SpotApi/UploadPrecomputedPublicKeyIds/`,
  `SpotApi/CreateBleDevice/create_ble_device.py`, `Auth/fcm_receiver.py` (legacy; unused).
  (`SpotApi/CreateBleDevice/{__init__,config,util}.py` stay: `FMDNCrypto/mcu_utils.py` imports them.)
- Top-level modules: `const.py`, `exceptions.py`, `_reauth_reason.py`, `entry_self_write.py`,
  `example_data_provider.py`, `location_row_markers.py`, `proto3_defaults.py`, `sound_pair.py`,
  `typing_utils.py`, `unknown_field_tree.py`, `redaction.py`, and for the auth extra
  `main.py`, `chrome_driver.py`, `browser_deps.py`.
- Never: the package `__init__.py` (HA setup; main.py's virtual package replaces it),
  `api.py`, `coordinator/`, `fmdn_finder/`, entity platforms. Plus repo-root `LICENSE` -> `_vendor/gfmy/LICENSE`.
- Measured at 1.11.0: 90 `.py` files, ~38.6k lines. No `__init__.py` in `_vendor/` or `_vendor/gfmy/`.

**Static checks in `sync_fork.py` (fail the sync, exit 1, listing file:line and target).**
- Every copied file must `compile()` under the running interpreter (3.15).
- AST-walk every copied file: all `import`/`from` (any depth; relative resolved) except bodies
  of `if TYPE_CHECKING:`, plus string args of `import_module("custom_components.googlefindmy...")`.
- Internal targets must resolve to a copied module or package, or be in `ALLOWED_MISSING`
  with its reason. For `from X import Y`, `Y` is accepted as an attribute of a copied `X`
  without checking that it exists (generated `*_pb2` classes and `TYPE_CHECKING`-only names
  gave false positives); only a missing `X` fails. `ALLOWED_MISSING`: `api` (main.py,
  `except ImportError`), `SpotApi.CreateBleDevice.create_ble_device` and
  `SpotApi.UploadPrecomputedPublicKeyIds.upload_precomputed_public_key_ids`
  (`nbe_list_devices._async_cli_main` only; never called), `get_proto_decoder`
  (attribute of main.py's virtual package).
- External top-level names must be stdlib or in `ALLOWED_EXTERNAL = {aiohttp, cryptography,
  ecdsa, google, grpclib, http_ece, pyscrypt, Cryptodome, gpsoauth, homeassistant
  (stubbed), selenium, undetected_chromedriver, webdriver_manager (optional, in try)}`.

**Fork seams used here.** `main.py:61-245`: import-time shim that registers the virtual package
`custom_components.googlefindmy` (`__path__` = the copy dir; lazy `get_proto_decoder`) and the
`homeassistant.*` stub finder (standalone mode switches on because the dir is not named
`custom_components/googlefindmy`). `main.py:247 _resolve_secrets_path` reads `GOOGLEFINDMY_SECRETS_PATH`.

**Interfaces.**

```text
uv run python packages/gateway/scripts/sync_fork.py --ref 1.11.0 [--clone PATH | --url URL]
uv run python packages/gateway/scripts/sync_fork.py --verify     # hashes vs UPSTREAM.md, no git
```

```python
# google/bootstrap.py — the only place that touches sys.modules / env for the fork
VENDOR_DIR: Final[Path]                         # .../_vendor/gfmy
FORK_LOG_LEVEL: Final = "WARNING"               # default only; the gateway passes settings.fork_log_level
def load_fork(secrets_path: Path, log_level: str | int = FORK_LOG_LEVEL) -> ModuleType
    # idempotent; sets os.environ["GOOGLEFINDMY_SECRETS_PATH"]; loads VENDOR_DIR/"main.py" with
    # importlib.util.spec_from_file_location under the name "custom_components.googlefindmy.main"
    # (inserted into sys.modules before exec); asserts the virtual package __path__ == [str(VENDOR_DIR)];
    # before exec, asserts find_spec("homeassistant") is None (else RuntimeError; afterwards the
    # fork's stub finder answers it); sets the "custom_components.googlefindmy" logger to log_level.
def fork_module(dotted: str) -> ModuleType     # import_module("custom_components.googlefindmy." + dotted)
```

`--clone` uses `git -C PATH archive <ref> custom_components/googlefindmy LICENSE`; default
`--url https://github.com/BSkando/GoogleFindMy-HA.git` via shallow clone into a temp dir.
The target dir is wiped and rewritten. `UPSTREAM.md`: repo URL, tag, commit, date, copy
rules, `ALLOWED_MISSING` with reasons, the DeprecationWarnings seen at import (below), and a
table `path | sha256`.

**Decisions.**
- Gateway runtime deps (fork `requirements.txt` bounds): `aiohttp>=3.11.8`,
  `cryptography>=43.0.3`, `ecdsa>=0.19.2`, `gpsoauth>=2.0.0`, `http-ece>=1.2.1`,
  `grpclib>=0.4.7`, `protobuf>=6.31.1`, `pycryptodomex>=3.23.0`, `pyscrypt>=1.6.2`. Not
  `httpx` (not in the closure). Note in UPSTREAM.md: `ecdsa` CVE-2024-23342 (signing timing;
  we only verify).
- mypy override: `module = ["custom_components.*", "homeassistant.*"]`,
  `ignore_missing_imports = true`, `follow_imports = "skip"`.
- Warnings policy (pytest `filterwarnings` in root `pyproject.toml`):
  `"error::DeprecationWarning"` for our code, then `"default::DeprecationWarning:custom_components.*"`
  so warnings raised from vendored modules are shown, not fatal. Vendored code is never patched
  for them; they are reviewed at each re-pin.
- Vendored code is imported only through `custom_components.googlefindmy.*` names (never
  `findhub_gateway._vendor...`), so each module and exception class exists exactly once.
- Every later vendored call goes through a module attribute at call time
  (`fork_module(...).fn(...)`), never `from ... import fn`, so tests can monkeypatch it.

**Done when.**
- Sync run against the local clone at `1.11.0` is committed; `--verify` passes.
- `test_sync_fork.py` builds a tiny fake fork in `tmp_path` (`git init`, a tag) and checks: rules
  copy/exclude correctly, an unknown internal import fails, an unknown external fails,
  `TYPE_CHECKING` imports ignored, `ALLOWED_MISSING` passes, a syntax error fails.
- `test_vendor_integrity.py` runs the verify function in-process (stops edits inside `_vendor/`).
- `test_vendor_imports.py` (session fixture `fork` = `load_fork(tmp secrets path)`), on 3.15:
  asserts `sys.version_info >= (3, 15)`; imports the gateway closure entry modules
  (`NovaApi.ListDevices.nbe_list_devices`, `NovaApi.ExecuteAction.LocateTracker.location_request`,
  `NovaApi.ExecuteAction.LocateTracker.decrypt_locations`, `Auth.fcm_receiver_ha`, `Auth.token_cache`,
  `SpotApi.GetEidInfoForE2eeDevices.get_owner_key`, `ProtoDecoders.decoder`, `exceptions`) inside
  `warnings.catch_warnings(record=True)` with `simplefilter("always")`; asserts no exception;
  asserts `"selenium" not in sys.modules`; **reports** every `DeprecationWarning` whose
  filename is under `_vendor/` (category, file:line, message) through `warnings.warn` of a
  custom `VendorDeprecationReport(UserWarning)` so they appear in pytest's summary — reported,
  not failing. Any DeprecationWarning from outside `_vendor/` fails the test.

**Out of scope.** Session, cache, any Google call (P6).

---

## P6 — Google adapter A: session, cache, devices

**Goal.** Keep the token cache and one HTTP session as the fork's CLI does, report
`auth.state`, list devices.

**Files.** `findhub_gateway/google/{session,adapter,mapping}.py`,
`tests/google/{test_fork_seams,test_session,test_devices_mapping,test_file_cache}.py`.

**Fork seams used (all must exist; `test_fork_seams.py` asserts each with `hasattr`).**
- `main.py:302 _register_file_cache(entry_id="") -> _FileCache` (registers via
  `Auth/token_cache.py:617 _register_instance`, `:666 _set_default_entry_id`),
  `main.py:1460 _clear_stale_adm_token(cache)`.
- `NovaApi/ListDevices/nbe_list_devices.py:68 async_request_device_list(*, session, cache, namespace)`
  (call with `namespace=""`, as `_resolve_cli_cache` `:205` yields for entry `""`).
- `ProtoDecoders/decoder.py:817 parse_device_list_protobuf(hex)`, `:1669
  get_devices_with_location(device_list)` (no `cache` -> stub rows, no decryption; keys
  `id, name, name_from_model, device_type, manufacturer, model, image_url, pair_date`),
  `DeviceUpdate_pb2.SpotDeviceType` (`DeviceUpdate.proto:384`).

**Interfaces.**

```python
# session.py
def read_auth_state(path: Path) -> AuthState
class GoogleSession:
    def __init__(self, secrets_path: Path, *, fork_log_level: str = "WARNING") -> None   # settings.fork_log_level
    main: ModuleType; cache: Any; http: aiohttp.ClientSession     # valid after open()
    async def open(self) -> None   # load_fork(secrets_path, fork_log_level); _register_file_cache(""); _clear_stale_adm_token(cache);
                                   # aiohttp.ClientSession(connector=TCPConnector(limit=16)); no enable_cleanup_closed
                                   # (deprecated no-op on 3.12.7+, a DeprecationWarning here)
    async def close(self) -> None
    def auth_state(self) -> AuthState      # file state, overridden by mark_revoked/mark_incomplete
    def mark_revoked(self) -> None; def mark_incomplete(self) -> None   # sticky until restart

# mapping.py — pure, no fork imports
def device_from_row(row: Mapping[str, Any], type_name: str | None) -> Device | None
def report_from_row(row: Mapping[str, Any]) -> LocationReport | None     # used in P7

# adapter.py
class GoogleBackend(Backend):
    def __init__(self, settings: GatewaySettings) -> None
    # P6 implements start/stop/auth_state/list_devices; locate + push_channel raise NotImplementedError until P7
```

**Decisions.**
- `read_auth_state`: no file, unreadable or not a JSON object -> `missing`; no non-blank
  `aas_token` and no `oauth_token` -> `missing`; account token present but no non-blank
  `shared_key` -> `incomplete`; else `ok`. `fcm_credentials` is not required: the receiver
  registers and writes them itself (hence the read-write mount).
- `start()`: if auth state is not `ok`, log once and do not open the session (health `down`,
  every call -> `auth_required`). No hot reload: after `findhub-auth`, restart the gateway;
  until then `auth_state()` keeps returning the state found at start, not the file's.
- Device mapping: `type = SpotDeviceType.Name(v).removeprefix("DEVICE_TYPE_").lower()`, `None`
  or unknown -> `"unknown"`; `paired_at` from `pair_date` epoch seconds; empty strings -> None;
  rows without `id` dropped; `name` falls back to `name_from_model`, then the id.
- Tests reset the token-cache registry per test as the fork's own tests do
  (`token_cache._INSTANCES = {}`, `token_cache._STATE["default_entry_id"] = None`).
  Device-list tests build a real `DevicesList` with the vendored `DeviceUpdate_pb2` (pattern
  from fork `tests/test_decoder_spot_schema.py`:
  `device.identifierInformation.canonicIds.canonicId.add(id=...)`,
  `device.information.deviceRegistration.deviceTypeInformation.deviceType = ...`) and
  monkeypatch `async_request_device_list` to return its hex. No recorded binary fixtures
  exist in the fork; build messages in code.
- Borrow fork `tests/test_main_file_cache.py` as `tests/google/test_file_cache.py`, adapted to
  get `main` from `load_fork` (keeps GPL headers; the gateway is GPL).

**Done when.** The tests above pass; `read_auth_state` table-tested; `GoogleBackend.list_devices`
returns mapped `Device`s from a built protobuf; no socket opened (conftest guard).

**Out of scope.** FCM, locate, CLI.

---

## P7 — Google adapter B: FCM, locate, error mapping

**Goal.** Real `locate` and push channel; `GATEWAY_BACKEND=google` fully wired.

**Files.** `google/{fcm,errors,adapter,mapping}.py`, `server.py`,
`tests/google/{test_fcm_channel,test_locate_mapping,test_error_mapping,test_fork_seams}.py`.

**Fork seams used (added to `test_fork_seams.py`).**
- `main.py:1477 _setup_fcm_receiver(cache) -> FcmReceiverHA` (inits for entry `""`, registers
  the `SimpleNamespace` coordinator stand-in `:1494-1508` and the provider `:1514-1518`).
- `NovaApi/ExecuteAction/LocateTracker/location_request.py:736 get_location_data_for_device(
  canonic_id, name, session=..., cache=..., namespace="") -> list[dict]`; `:308
  register_fcm_receiver_provider(getter)`; `:264 FcmReceiverProtocol` (2 methods);
  `:87 LocationRequestNotAcceptedError(.stage)`, stages `:74`. Note `:1111-1137`: after the
  accept point the fork waits `LOCATION_REQUEST_TIMEOUT_S = 30` (`const.py:1227`) and then
  returns `[]` — a timeout is not an exception.
- `Auth/fcm_receiver_ha.py:1070 get_health_snapshots()`, `:1148 nudge_retry(entry_id)`,
  `:4092 async_stop(timeout)`, `:5121 async_register_for_location_updates(id, cb)`,
  `:5167 async_unregister_for_location_updates(id)`.
- Location row keys (`decrypt_locations.py:2767-2845`): `latitude, longitude, altitude,
  accuracy, last_seen (epoch s), status (Common.Status name, Common.proto:30), is_own_report,
  semantic_name`; rows with `metadata_only` are not reports.

**Interfaces.**

```python
# fcm.py
class ReceiverProxy:                        # implements FcmReceiverProtocol; __getattr__ forwards the rest
    def __init__(self, receiver: Any) -> None
    async def async_register_for_location_updates(self, device_id: str, callback: Callable[[str, str], None]) -> str | None
    async def async_unregister_for_location_updates(self, device_id: str) -> None
    def begin(self, device_id: str) -> None; def push_seen(self, device_id: str) -> bool
class FcmPushChannel(PushChannel):
    def __init__(self, session: GoogleSession) -> None
    async def start(self) -> None   # receiver = await main._setup_fcm_receiver(cache); proxy; then
                                    # register_fcm_receiver_provider(lambda entry_id=None: proxy)
    async def stop(self) -> None    # await asyncio.wait_for(receiver.async_stop(), 10)
    def snapshot(self) -> PushSnapshot   # get_health_snapshots().get("") ; missing -> unhealthy
    def nudge(self) -> None              # nudge_retry("")
    async def restart(self) -> None
    @property def proxy(self) -> ReceiverProxy

# errors.py
def map_exception(exc: BaseException, session: GoogleSession, on_push_failure: Callable[[], None]) -> GatewayError
```

**Decisions.**
- The proxy wraps each callback: set `seen[device_id] = True` (thread-safe; the receiver
  may call from a worker thread), then call the original. `locate`: `proxy.begin(id)`; call
  the fork; on `[]`: no push seen -> `locate_timeout` ("accepted, no push within 30 s"; the
  fork's own dead-token detector handles re-registration); push seen -> `[]` (device answered,
  nothing known). Coalescing (P3) guarantees one in-flight locate per device.
- `report_from_row`: skip `metadata_only` or `last_seen is None`; `observed_at =
  fromtimestamp(last_seen, UTC)`; `source = own if is_own_report else network`; `status =
  status.lower()` if in `SEMANTIC, LAST_KNOWN, CROWDSOURCED, AGGREGATED` else `unknown`;
  `semantic_label = semantic_name`; `altitude_m`, `accuracy_m` float or None (0 accuracy -> None);
  `battery_pct = None` (v1: no `LocatePhone` path).
- Error mapping (first match wins; `asyncio.CancelledError` is always re-raised):

| Fork exception (file:line) | code | HTTP | side effect |
|---|---|---|---|
| `LocationRequestNotAcceptedError` stage `no_fcm_token`/`fcm_registration_failed` (`location_request.py:87`) | `push_unavailable` | 503 | `watchdog.report_failure()` |
| `RuntimeError` "FCM receiver provider ..." (`location_request.py:814,826`) | `push_unavailable` | 503 | same |
| `LocationRequestNotAcceptedError` other stages | `upstream_error` | 502 | — |
| `NovaAuthPermanentError` (`nova_request.py:399`), `SpotAuthPermanentError` (`spot_request.py:95`), `InvalidAasTokenError` (`Auth/token_retrieval.py:58`), stub `homeassistant.exceptions.ConfigEntryAuthFailed` (raised `get_owner_key.py:173,407`) | `auth_required` | 503 | `session.mark_revoked()` |
| `SharedKeyMissingError` (`decrypt_locations.py:504`) | `auth_required` | 503 | `session.mark_incomplete()` |
| other `DecryptionError` (`:446`; `SharedKeyMismatchError`, `StaleOwnerKeyError`, `OwnerKeyInvalidError`, `OwnerKeyVersionUnavailableError`, `OwnReportIdentityMismatchError`) | `decrypt_failed` | 500 | — |
| `OwnerKeyLookupTransientError` (`:551`), `NovaError` and subclasses incl. non-permanent `NovaAuthError` (`nova_request.py:335-499`), `SpotError` subclasses (`spot_request.py:91-115`), `SpotApiEmptyResponseError` (`get_eid_info_request.py:49`), `aiohttp.ClientError`, `TimeoutError` raised inside the fork | `upstream_error` | 502 | — |
| `MissingTokenCacheError`, `MissingNamespaceError` (`exceptions.py:37,46`) | `internal_error` | 500 | — |
| empty result with no push seen | `locate_timeout` | 504 | — |
| anything else | `internal_error` | 500 | log traceback |

  Classes are resolved after `load_fork` by attribute lookup; `ConfigEntryAuthFailed` via
  `import_module("homeassistant.exceptions").ConfigEntryAuthFailed` (the stub caches the
  generated class, so identity is stable).
- `list_devices` keeps its `devices_timeout_s` timeout and maps through `map_exception`
  (timeout -> `upstream_error`, unknown -> `internal_error`).
- Backend lifecycle: `start()` = session.open, channel.start (only when auth ok); a channel
  start failure is logged and left to the watchdog's restart. `stop()` = channel.stop, session.close;
  `FcmPushChannel.stop()` is bounded by `asyncio.timeout(10)` and logs errors.
- Push-failure wiring: `GoogleBackend.set_push_failure_hook(cb)`; `create_app` sets it via
  `getattr` with `watchdog.report_failure`.
- `locate` before start or without auth -> `auth_required`; `push_channel()` is `None` when
  auth is not ok or the channel is not started.
- `type_name(pb2, value)` and `fetch_devices(http, cache)` are shared (`mapping.py`,
  `adapter.py`) with P8.

**Done when.** Tests: proxy flag set via a fake receiver calling the wrapped callback from a
thread; fork returning rows -> mapped reports (all four statuses, semantic row with null coords,
metadata row skipped); `[]` + no push -> 504; `[]` + push -> 200 empty; every table row maps
(instantiate the real vendored classes); `ConfigEntryAuthFailed` flips health to `down`
with `revoked`; `FcmPushChannel` against a fake receiver returned by a monkeypatched
`_setup_fcm_receiver`; full API test with `GoogleBackend` whose fork calls are monkeypatched.

**Out of scope.** Phones via `LocatePhone`, sound, live Google (manual smoke in P14 README).

---

## P8 — Host auth CLI

**Goal.** `findhub-auth --out data/secrets/secrets.json [--reauth] [--debug] [--no-account-check] [--check]`
runs the fork's standalone login without its interactive menu and writes a complete file.

**Files.** `findhub_gateway/auth_cli.py`, `pyproject.toml` (script `findhub-auth`), `tests/test_auth_cli.py`,
`tests/google/test_fork_seams.py` (add names).

**Fork seams.** `main.py:579 _RunOptions`, `:590 _RUN_OPTIONS`, `:851 _ensure_authenticated()`,
`:1635 _clear_stale_tokens_for_reauth() -> restore | None`, `:302 _register_file_cache`,
`:975 _ensure_aas_token`, `:1791 _deferred_writes`, `:1347 _ensure_vault_keys`,
`:1460 _clear_stale_adm_token`, `:1477 _setup_fcm_receiver`, `:1834 _await_push_credentials`,
`:2418 _configure_cli_logging`, `KeyBackup/shared_key_retrieval.py:233 _ENV_CLI_PROCESS`.
Device listing reuses `google.adapter.fetch_devices` (shared with `GoogleBackend`).

**Decisions.**
- Mirror `main.py:2499 _run_cli` + `:2166 _run_cli_bootstrap` minus the tracker menu and the
  SIGTERM machinery, in this order: `load_fork(out)`, set `os.environ[_ENV_CLI_PROCESS] = "1"`,
  `_configure_cli_logging`, `_RUN_OPTIONS.set(_RunOptions(reauth=..., account_check=...))`; if
  `--reauth`: `restore = _clear_stale_tokens_for_reauth()`; `_ensure_authenticated()` (on any
  `BaseException`: call `restore()` if set, re-raise); `cache = _register_file_cache("")`; then
  in `asyncio.run`: one aiohttp session, `_ensure_aas_token(cache)`, `with _deferred_writes(cache):`
  `_ensure_vault_keys`, `_clear_stale_adm_token`, `fcm = _setup_fcm_receiver(cache)`,
  `_await_push_credentials`; then list devices via P6's adapter code and print the count and
  names; finally `fcm.async_stop()`.
- Not calling `main._main`: its `_async_cli_main` needs the excluded
  `UploadPrecomputedPublicKeyIds` (side effects on custom trackers) and opens an `input()` menu.
- Do not set `GOOGLEFINDMY_CONTAINER_LOGIN` (it changes Chrome handling and texts for noVNC).
- `--check`: no browser; print `read_auth_state(out)` and exit 0 if `ok` else 2.
- Output via `sys.stdout.write` (T20). Exit codes: 0 ok, 2 incomplete, the fork's `SystemExit`
  codes pass through. Before the fork's flow (and its "Press Enter"), a preflight imports
  `selenium` and `undetected_chromedriver`; any ImportError (also a missing `distutils`,
  which the extra's `setuptools` provides on 3.12+) -> message "run it with
  `uv run --package findhub-gateway --extra auth findhub-auth ...`", exit 1. The fork
  catches its own ImportError, so this check must come first.

**Done when.** Tests monkeypatch every seam with recording fakes and assert call order,
env vars, restore-on-failure, `--check` codes; no selenium needed in the test env.

**Out of scope.** Docker login container (the fork's `docker-login/` stays a documented fallback).

---

## P9 — Tracker domain and rules

**Goal.** Pure types and rules; no I/O.

**Files.** `packages/tracker/src/findhub_tracker/{domain,rules,geo}.py`,
`tests/{conftest,test_rules_movement,test_rules_health,test_geo}.py`.

**Interfaces.**

```python
# domain.py
@dataclass(frozen=True, slots=True)
class LocationFix: device_id: str; observed_at: datetime; received_at: datetime
    latitude: float | None; longitude: float | None; altitude_m: float | None; accuracy_m: float | None
    source: str; status: str; semantic_label: str | None; battery_pct: int | None
    @property def has_coordinates(self) -> bool
@dataclass(frozen=True, slots=True)
class DeviceInfo: id: str; name: str; type: str; manufacturer: str | None; model: str | None; last_listed_at: datetime
def fix_from_report(device_id: str, r: LocationReport, received_at: datetime) -> LocationFix

# events (all frozen dataclasses, field `at: datetime` first)
Moved(at, device_id, device_name, previous: LocationFix, current: LocationFix, distance_m: float)
AuthRequired(at, state: str); AuthRestored(at)
GatewayDown(at, reason: str); GatewayRecovered(at, down_since: datetime)
LocateFailing(at, device_id, device_name, code: str, consecutive: int); LocateRecovered(at, device_id, device_name)
type DomainEvent = Moved | AuthRequired | AuthRestored | GatewayDown | GatewayRecovered | LocateFailing | LocateRecovered

# geo.py
def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float

# rules.py
def movement(prev: LocationFix | None, cur: LocationFix, *, device_name: str, threshold_m: float, at: datetime) -> Moved | None
class HealthRules:            # state machine, in memory
    def __init__(self, *, locate_fail_threshold: int = 3, gateway_down_after_cycles: int = 2) -> None
    def on_cycle_health(self, health: Health | None, at: datetime, *, devices_error: str | None = None) -> list[DomainEvent]   # None = unreachable
    def on_locate_ok(self, device_id: str, device_name: str, at: datetime) -> list[DomainEvent]
    def on_locate_error(self, device_id: str, device_name: str, code: str, at: datetime) -> list[DomainEvent]
    def should_locate(self) -> bool       # still exists; the service no longer uses it
def locatable(health: Health | None) -> bool   # pure: health present, auth ok, status not down/degraded
```

**Decisions.**
- A `devices_error` (problem code) with otherwise locatable health counts as an unhealthy cycle,
  reason `device list failed (<code>)`.
- Movement: both fixes have coordinates, `cur.observed_at > prev.observed_at`, and
  `d > threshold_m` **and** `d > (prev.accuracy_m or 0) + (cur.accuracy_m or 0)` (jitter guard).
- Health: auth state not `ok` -> `AuthRequired` on the edge only, `AuthRestored` when ok again.
  Unhealthy cycle = unreachable, `down` with auth ok, or `degraded`; `GatewayDown` after
  `gateway_down_after_cycles` consecutive unhealthy cycles (edge), `GatewayRecovered` on the
  first healthy cycle after a `GatewayDown`. Auth problems never also raise `GatewayDown`.
- Per device: consecutive errors with codes `locate_timeout`, `upstream_error`,
  `internal_error`, `unreachable` -> `LocateFailing` when the count reaches
  `locate_fail_threshold` (edge); `decrypt_failed` alerts at the first occurrence;
  `push_unavailable` and `auth_required` do not count per device. `LocateRecovered` only after
  a `LocateFailing`. Rule state is not persisted; a restart may re-alert once.
  The code sets are built from `ProblemCode` members and `UNREACHABLE_CODE`, never bare strings.

**Done when.** Table-driven tests for each rule edge, including no duplicate alerts across
10 failing cycles and the jitter guard.

**Out of scope.** Battery rules, summaries.

---

## P10 — Tracker store

**Goal.** SQLAlchemy Core schema and a small synchronous store API.

**Files.** `findhub_tracker/{db,store}.py`, `tests/test_store.py`.

**Interfaces.**

```python
# db.py
class UtcDateTime(TypeDecorator[datetime]):   # stores naive UTC; returns aware UTC; rejects naive input
metadata = MetaData()
devices_table = Table("devices", metadata, ...)
    # id: str PK; name, type: str; manufacturer, model: str | None
    # first_seen_at, last_listed_at: UtcDateTime   (columns = DeviceInfo fields + first_seen_at)
fixes_table = Table("fixes", metadata, ...)
    # id: int PK autoincrement; device_id: str FK devices.id; observed_at, received_at: UtcDateTime
    # latitude, longitude, altitude_m, accuracy_m: float | None; source, status: str
    # semantic_label: str | None; battery_pct: int | None   (columns = LocationFix fields + id)
    # UniqueConstraint("device_id", "observed_at", "source", name="uq_fix_device_observed_source")
    # Index("ix_fix_device_observed", "device_id", "observed_at"); Index("ix_fix_observed", "observed_at")
def make_engine(url: str) -> Engine      # sqlite: check_same_thread=False, PRAGMA journal_mode=WAL,
                                         # foreign_keys=ON; creates parent dir for file URLs; create_all

# store.py — synchronous; the service calls it via asyncio.to_thread
class Store:
    def __init__(self, engine: Engine) -> None
    @classmethod def from_url(cls, url: str) -> Store
    def upsert_devices(self, devices: Sequence[DeviceInfo]) -> None
    def devices(self) -> list[DeviceInfo]
    def save_fixes(self, fixes: Sequence[LocationFix]) -> int     # inserted count; duplicates ignored
    def last_fix(self, device_id: str, *, with_coordinates: bool = False) -> LocationFix | None
    def history(self, device_id: str | None = None, *, since: datetime | None = None,
                until: datetime | None = None, limit: int | None = None) -> list[LocationFix]   # newest first
    def fix_counts(self) -> dict[str, int]
    def prune(self, older_than: datetime) -> int                 # by observed_at
```

**Decisions.** Dedup by `(device_id, observed_at, source)` with `INSERT ... ON CONFLICT DO
NOTHING` (SQLAlchemy sqlite/postgresql `insert`); within one batch, coordinate-bearing fixes
win (sorted first). The domain dataclasses (`LocationFix`, `DeviceInfo`) are the single definition of a fix and a
device; there are no row classes. The store converts rows generically (`dataclasses.fields` on
read, `asdict` on write), and a test asserts the table columns match the dataclass fields.
`upsert_devices` is one `ON CONFLICT DO UPDATE` that sets `first_seen_at` only on insert.
Schema via `metadata.create_all`; no Alembic in v1. Old-DB migration out of scope.
Default URL `sqlite:///data/tracker/tracker.db`.

**Done when.** Tests on `sqlite://` (memory, `StaticPool`) and a `tmp_path` file: dedup,
aware round trip, history order/filters, `last_fix(with_coordinates=True)` skips semantic
fixes, prune count, FK enforced.

**Out of scope.** Event table, Postgres tests.

---

## P11 — Tracker settings, source, notifier, heartbeat

**Goal.** The adapters around the core loop.

**Files.** `findhub_tracker/{settings,source,notify,heartbeat}.py`,
`tests/{fakes,test_source,test_notify,test_heartbeat,test_settings}.py`.

**Interfaces.**

```python
# settings.py (pydantic-settings, no prefix)
class TrackerSettings(BaseSettings):
    gateway_url: str = "http://gateway:8080/v1"; gateway_token: SecretStr | None = None   # GATEWAY_URL, GATEWAY_TOKEN
    database_url: str = "sqlite:///data/tracker/tracker.db"                            # DATABASE_URL
    poll_interval_s: float = 300; retry_interval_s: float = 30 (>0); locate_timeout_s: int = DEFAULT_LOCATE_TIMEOUT_S; locate_concurrency: int = 2   # POLL_INTERVAL_S, RETRY_INTERVAL_S, LOCATE_TIMEOUT_S, LOCATE_CONCURRENCY
    move_threshold_m: float = 100                                                     # MOVE_THRESHOLD_M
    locate_fail_threshold: int = 3; gateway_down_after_cycles: int = 2                # LOCATE_FAIL_THRESHOLD, GATEWAY_DOWN_AFTER_CYCLES
    retention_days: int = 90                                                          # RETENTION_DAYS
    healthchecks_url: str | None = None                                               # HEALTHCHECKS_URL
    notifier: Literal["log"] = "log"; log_level: str = "INFO"                         # NOTIFIER, LOG_LEVEL

# source.py
class LocationSource(Protocol):
    async def health(self) -> Health                  # raises GatewayUnreachable
    async def devices(self) -> list[Device]           # raises findhub_contract GatewayError subclasses
    async def locate(self, device_id: str) -> LocateResult
class GatewaySource(LocationSource):
    def __init__(self, client: GatewayClient, *, locate_timeout_s: int) -> None

# notify.py
@dataclass(frozen=True) class Notification:  (exactly as repo-layout.md)
class Notifier(Protocol): async def send(self, n: Notification) -> None
class LogNotifier(Notifier)                     # high -> WARNING, else INFO; logger "findhub_tracker.notify"
def notification_for(event: DomainEvent) -> Notification
def build_notifier(settings: TrackerSettings) -> Notifier

# heartbeat.py
class Heartbeat:
    def __init__(self, url: str, client: httpx.AsyncClient, *, timeout_s: float = 10) -> None
    async def ping(self, *, ok: bool) -> None        # GET url or url + "/fail"; errors logged, never raised
```

**Decisions.** `notification_for`: `Moved` -> normal, title "<name> moved", body distance +
time, `url = https://www.google.com/maps?q=<lat>,<lon>`; `AuthRequired` -> high, body "run
findhub-auth on the host, then restart the gateway"; `GatewayDown`, `LocateFailing` -> high;
recoveries -> low. `tests/fakes.py` provides `FakeSource` (scripted per cycle),
`RecordingNotifier`, and a fixed clock, shared by P12/P13.

**Done when.** `GatewaySource` tested over `httpx.MockTransport`; one test per event type
for `notification_for`; heartbeat hits `/fail` and survives a transport error; settings
read the env names above.

**Out of scope.** Any real notifier backend (Discord, ntfy, …).

---

## P12 — Tracker service loop

**Goal.** `TrackerService` runs the cycle on a fixed rate and never dies on a single failure.

**Files.** `findhub_tracker/service.py`, `tests/test_service.py`.

**Interfaces.**

```python
@dataclass(frozen=True) class CycleReport: started_at: datetime; healthy: bool; located: int
    failed: int; new_fixes: int; events: int; skipped: bool = False
class TrackerService:
    def __init__(self, *, source: LocationSource, store: Store, notifier: Notifier,
                 heartbeat: Heartbeat | None, settings: TrackerSettings,
                 now: Callable[[], datetime] = utcnow) -> None
    async def run_cycle(self) -> CycleReport
    async def run_forever(self, stop: asyncio.Event) -> None
```

**Decisions.**
- Cycle: `health()` (any `GatewayError` -> None); if `locatable(health)`: `devices()`, its
  `GatewayError` code becomes `devices_error`; then exactly one
  `rules.on_cycle_health(health, at, devices_error=...)`; only when devices were listed:
  `store.upsert_devices`, locate all devices with
  `asyncio.Semaphore(locate_concurrency)`; per result: `prev = last_fix(with_coordinates=True)`,
  convert reports, `save_fixes`, movement on the newest coordinate fix newer than `prev`,
  `on_locate_ok`; per `GatewayError`: `on_locate_error(code)`. A `devices()` failure counts
  as an unhealthy cycle.
- `CycleReport.healthy` and heartbeat `ok` = status ok, auth ok and devices listed.
- Each event -> `notification_for` -> `notifier.send`, each send in its own try/except (logged).
- Heartbeat after every cycle: `ok = CycleReport.healthy`.
- Prune at startup and then when 24 h have passed since the last prune:
  `prune(now - retention_days)`.
- Schedule: fixed rate; next start = previous start + interval; an overrunning cycle starts
  the next one immediately (no backlog). `stop` ends the wait at once and lets the running
  cycle finish (bounded by locate timeouts).
- Skipped cycle (`CycleReport.skipped`: health not `locatable`; a failed device listing is not a
  skip): until the next regular tick, `run_forever` probes only `GET /health` every
  `retry_interval_s` (no probing if >= `poll_interval_s`). Probes do not feed the rules, notifier
  or heartbeat and log at DEBUG. When a probe finds the gateway locatable, a full cycle runs at
  once and the fixed-rate schedule restarts from its start. `GatewayDown` timing is unchanged
  (counted in regular cycles).
- One INFO line per cycle (`cycle: located=.. failed=.. new_fixes=.. events=..`, or
  `cycle skipped: <reason>`); the CLI sets `httpx`/`httpcore` loggers to WARNING.
- Store calls via `asyncio.to_thread`. Any unexpected exception in a cycle is logged with
  traceback and the loop continues.

**Done when.** Tests with `FakeSource`/`RecordingNotifier`/in-memory store: a move emits one
notification; the same report twice stores one fix; auth required skips locates and alerts once;
gateway unreachable twice -> one `GatewayDown`, then `GatewayRecovered`; 3 timeouts ->
`LocateFailing`; a notifier that raises does not stop the cycle; prune runs once per 24 h;
`run_forever` stops promptly on `stop`.

**Out of scope.** CLI, signals.

---

## P13 — Tracker CLI

**Goal.** `findhub-tracker run | status | history | export`.

**Files.** `findhub_tracker/cli.py`, `pyproject.toml` (script `findhub-tracker = "findhub_tracker.cli:main"`),
`tests/test_cli.py`.

**Decisions.**
- argparse; settings built once in `main(argv: Sequence[str] | None = None) -> int`; logging
  `basicConfig(level=LOG_LEVEL)` with UTC timestamps. Output via `sys.stdout.write` (T20).
- `run`: build store, `GatewayClient`, `GatewaySource`, notifier, heartbeat; SIGTERM/SIGINT set
  `stop`; `asyncio.run(service.run_forever(stop))`.
- `status [--no-gateway]`: gateway health (5 s timeout, "unreachable" on failure), then one line per
  device: name, id, last fix time (UTC) and age, lat/lon, accuracy, fix count.
- `history DEVICE [--since ISO | --days N] [--limit N=50]`: DEVICE = id or case-insensitive unique
  name; ambiguous/unknown -> exit 2 with candidates.
- `export --format csv|json [--device D] [--since] [--until] [--out PATH|-]`: columns
  `device_id, device_name, observed_at, latitude, longitude, altitude_m, accuracy_m, source,
  status, semantic_label, battery_pct, received_at`; JSON = list of objects with the same keys;
  times ISO `Z`.

**Done when.** Tests call `main([...])` with a temp SQLite file and `capsys`: status without
gateway, history by name, CSV header + rows, JSON parse, ambiguous name exit 2.

**Out of scope.** Imports from old DBs.

---

## P14 — Containers and docs

**Goal.** One-command deployment.

**Files.** `packages/gateway/Dockerfile`, `packages/tracker/Dockerfile`, `.dockerignore`,
`compose.yaml`, `.env.example`, `README.md` (repo-layout.md's compose sketch is already
corrected; follow it).

**Decisions.**
- Build context is the repo root (uv workspace): `build: {context: ., dockerfile: packages/<x>/Dockerfile}`.
  Images: **`python:3.15-slim`** + `uv` (copied from `ghcr.io/astral-sh/uv`), `uv sync --frozen
  --no-dev --package findhub-<x>` (gateway without `[auth]`), non-root user with `ARG UID=1000`
  so the bind-mounted `secrets.json` stays writable.
- Gateway: no published ports; `SECRETS_PATH=/data/secrets/secrets.json`; healthcheck as in
  repo-layout (`/v1/health`, interval 60 s, retries 3, start_period 60 s); `restart: unless-stopped`.
- Tracker: `depends_on: gateway: {condition: service_started}` (not `service_healthy`: a
  gateway that is `down` for auth must not keep the tracker from starting and alerting);
  `DATABASE_URL=sqlite:////data/tracker.db`; `env_file: .env`; `restart: unless-stopped`.
- `.env.example` lists every tracker and gateway env var from P2/P4/P11 with defaults.
- README: Python 3.15 + uv; host auth in one command (a plain `uv run` drops the extra:
  `uv run --package findhub-gateway --extra auth findhub-auth --out data/secrets/secrets.json`), `docker compose up -d`,
  `docker compose exec tracker findhub-tracker status`, re-auth = run `findhub-auth` then
  `docker compose restart gateway`, dev mode `GATEWAY_BACKEND=fake`, fork update routine
  (`sync_fork.py --ref <tag>`, tests, read the vendored DeprecationWarning report, review the
  fork's `main.py` diff), and a manual live smoke checklist (list, locate one tag).

**Done when.** `docker compose config` valid; `docker compose build` succeeds; with
`GATEWAY_BACKEND=fake` both services start, `findhub-tracker status` shows the two demo
devices after one cycle; `make check` green.

**Out of scope.** Registry publishing, TLS, Postgres service.

---

## Open questions (with the default used above)

1. **Phones.** Locate phones through `LocatePhone` (battery, phone action 4)? Default: no;
   phones with a canonic id go through the tracker path, `battery_pct` stays null.
2. **Secrets hot reload.** Watch `secrets.json` and re-open the session after re-auth?
   Default: no; restart the gateway.
3. **Rule state across tracker restarts.** Default: in memory; one possible repeat alert.
4. **Healthchecks semantics.** Ping `/fail` when the gateway is unhealthy or auth is
   required, or only signal tracker liveness? Default: `/fail` on those cycles.
5. **Database engines.** Default: SQLite only tested; `DATABASE_URL` accepts any SQLAlchemy
   URL, no Postgres driver shipped.
6. **Custom (ESP32) trackers.** Need `UploadPrecomputedPublicKeyIds` (excluded). Default: unsupported.
7. **Fork push wait.** The fork caps the push wait at 30 s internally; we do not patch it.
   Default: accept; revisit if `locate_timeout` is frequent for healthy tags.
8. **Python 3.15 runtime risk.** The fork develops on 3.14; 3.15 is checked only by P5's
   import test, not by running the fork's suite. Default: accept; if the import test reports
   breaking DeprecationWarnings or a runtime fault appears, pin the gateway image to 3.14.
