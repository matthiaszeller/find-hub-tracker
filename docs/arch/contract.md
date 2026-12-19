# Map: `contract` (`packages/contract/src/findhub_contract/`)

State: `dev` 3723424 (refactor v2, step C). Numbers and import graph from
[`docs/refactor/baseline.md`](../refactor/baseline.md); HTTP contract in
[`docs/rewrite/gateway-api.md`](../rewrite/gateway-api.md).

## 1. Purpose

The shared, MIT-licensed definition of the gateway's `/v1` HTTP API: pydantic wire models,
problem codes and their statuses, the client-side exception hierarchy, and an async httpx
client. The gateway imports it to build responses; the tracker imports it to call the
gateway, so it is also the GPL boundary (it may import neither service, ruff TID251).

## 2. Modules

4 modules, 569 source lines, 254 test lines (flat `tests/`: `test_client`, `test_models`,
`test_smoke`; the client is tested through `httpx.MockTransport`).

| module | lines | responsibility | key public names |
|---|---|---|---|
| `__init__` | 89 | Re-exports everything; `__version__` from package metadata | `__all__` (35 names) |
| `models` | 216 | Wire models, open enums, `UtcDateTime`, problem codes and their HTTP status | `Device`, `DeviceList`, `LocateRequest`, `LocateResult`, `LocationReport`, `Health`, `AuthHealth`, `PushHealth`, `Problem`, `ProblemCode`, `PROBLEM_STATUS`, `PROBLEM_TYPE_BASE`, locate timeout bounds |
| `errors` | 88 | Client-side exceptions, one per problem code, and the code-to-class map | `GatewayError` + 9 subclasses, `GatewayUnreachable`, `UNREACHABLE_CODE`, `error_from_problem` |
| `client` | 176 | Async client for the three endpoints; maps transport and HTTP failures to `errors` | `GatewayClient`, `DEFAULT_REQUEST_TIMEOUT_S` |

## 3. Dependencies

```mermaid
flowchart LR
    init["__init__"] --> client & errors & models
    client --> errors --> models
    client --> models
```

No cycles. Third-party: `pydantic` (`models`, `client`), `httpx` (`client`). No workspace
imports (enforced by `packages/contract/ruff.toml`).

## 4. Public interface and who uses it

Everything is imported from the package root; nobody imports a submodule directly.

| group | names | gateway (server) | tracker (client) |
|---|---|---|---|
| Resource models | `Device`, `DeviceList`, `LocationReport`, `LocateRequest`, `LocateResult` | builds them (`api`, `backend`, `devices`, `locate`, `fake`, `google.adapter`, `google.mapping`) | parses them (`source`, `service`, `domain`) |
| Health models | `Health`, `HealthStatus`, `AuthHealth`, `AuthState`, `PushHealth` | builds them (`health`, `push`, `api`); `AuthState` also in `google.session`, `auth_cli` | reads them (`service`, `rules`) |
| Report enums | `ReportSource`, `ReportStatus` | `fake`, `google.mapping` | via `LocationReport` only |
| Problems | `Problem`, `ProblemCode`, `PROBLEM_STATUS`, `PROBLEM_TYPE_BASE` | `errors.problem_response` renders them; `ProblemCode` used in `devices`, `locate`, `google.errors`, `google.adapter`, `api` | `rules` matches `ProblemCode` values |
| Client | `GatewayClient` | - | `cli` builds it; `source.GatewaySource` wraps it |
| Errors | `GatewayError`, `UNREACHABLE_CODE` | - (has its own `GatewayError`) | `service`, `cli` catch `GatewayError` and read `.code`; `rules` compares codes |
| Errors, per code | `DeviceNotFound` … `InternalError`, `GatewayUnreachable`, `error_from_problem` | - | not in `src/`; only `tracker/tests` (`test_source`, `test_service`) |
| Constants | `DEFAULT_/MIN_/MAX_LOCATE_TIMEOUT_S` | - | `settings` default and bounds |
| Unused outside contract | `UtcDateTime`, `DEFAULT_REQUEST_TIMEOUT_S` | - | - (`tracker/db.py` defines its own `UtcDateTime` column type) |

## 5. Main flow: tracker call to models or errors

1. `tracker.cli` opens `GatewayClient(gateway_url, token=...)` as an async context
   manager; `GatewaySource` holds it and passes `locate_timeout_s` on each call.
2. `locate(device_id, timeout_s)` builds `LocateRequest` (pydantic checks 5–120 here,
   before sending), sets the read timeout to `timeout_s + 10` s so the gateway's own
   `locate_timeout` problem arrives first, URL-quotes the id, and calls `_send`.
3. `_send` does one `httpx` request (no retries). `httpx.TimeoutException` and any other
   `httpx.HTTPError` become `GatewayUnreachable` (code `unreachable`, no status).
4. `_parse`: status 200 validates the body into the target model (`DeviceList`,
   `LocateResult`); a body that fails validation also becomes `GatewayUnreachable`.
5. Any other status goes to `_error_for`: the body is parsed as `Problem` and
   `error_from_problem` picks the subclass by `code` (unknown code: plain `GatewayError`);
   a non-problem body becomes `GatewayUnreachable`.
6. `health()` differs: 200 **and 503** with a valid `Health` body return `Health`; a 503
   whose body is a problem (e.g. `auth_required`) raises instead.
7. The tracker catches `GatewayError` and switches on the string `e.code`, not on the
   subclass (`service.py:115,138,241`, `rules.py:24-31`).

Server side mirrors it: gateway code raises its own `findhub_gateway.errors.GatewayError`
(a `ProblemCode`), and `problem_response` turns it into `Problem` with
`PROBLEM_STATUS[code]` and `PROBLEM_TYPE_BASE + code`.

## 6. Surprising or hard to follow

- **Two `GatewayError` classes.** `findhub_contract.GatewayError` (client-side, `code: str`,
  optional `status`) and `findhub_gateway.errors.GatewayError` (server-side,
  `code: ProblemCode`, title defaults from a table) share a name but not a type. The
  tracker's `domain` also has an event named `AuthRequired`, same as the contract exception.
- **The per-code subclasses are unused in production.** The tracker dispatches on
  `.code` strings; `DeviceNotFound` and friends appear only in tests. Two parallel
  tables map codes: `errors._BY_CODE` (code to class) and `models.PROBLEM_STATUS`
  (code to status, used only by the gateway).
- **`GatewayUnreachable` covers more than "unreachable".** It is also raised for a 200
  body that fails validation and for an error body that is not a problem document, and
  it is a `GatewayError` subclass whose `unreachable` code is not a `ProblemCode`
  (`UNREACHABLE_CODE` is a separate string constant).
- **`locate` raises `ValueError`**, not a `GatewayError`, for an out-of-range `timeout_s`
  (a wiring mistake, checked before sending); only `None` means the default (65), `0` is
  rejected. The tracker bounds `LOCATE_TIMEOUT_S` with the same constants (fixed in R02, C-05).
- **Lossy time serialisation.** `UtcDateTime` serialises with `strftime("%...%SZ")`, so
  microseconds are dropped on the wire (`models.py:48`); the tracker defines a different
  `UtcDateTime` (an SQLAlchemy column type) under the same name.
- **Enums are open except one.** `HealthStatus`, `AuthState`, `ReportSource`,
  `ReportStatus` map unknown values to `unknown` (`_OpenEnum._missing_`), while
  `ProblemCode` is a closed `StrEnum` and `Problem.code` is typed `str` so that unknown
  codes still parse.
- **`Problem.status` is trusted over the HTTP status**: the exception's `status` comes
  from the body, not `response.status_code`.
- **`base_url` must already contain `/v1`**; the client appends paths relative to it.
- **`devices(refresh=True)` exists but the tracker never passes it**; `GatewaySource`
  is a second pass-through layer over `GatewayClient` (`tracker/source.py:24-41`).
- **`models` holds server-only data** (`PROBLEM_STATUS`, `PROBLEM_TYPE_BASE` =
  `https://findhub.local/problems/`), which the client never reads.

## Owner notes

