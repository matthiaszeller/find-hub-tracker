# Map: `contract` (`packages/contract/src/findhub_contract/`)

Checked against `9ae2595`. The HTTP contract itself (paths, JSON, auth) is in
[`docs/rewrite/gateway-api.md`](../rewrite/gateway-api.md).

## Purpose

The shared, MIT-licensed definition of the gateway's `/v1` HTTP API: pydantic wire models,
problem codes with their HTTP status, the client-side exception, and an async httpx client.
The gateway imports it to build responses; the tracker imports it to call the gateway. It is
the one edge from tracker to gateway and the GPL boundary: it imports neither service (ruff
TID251 in `packages/contract/ruff.toml`). Third-party: `pydantic`, `httpx`.

## Modules

Three flat modules plus `__init__`; everything is imported from the package root (`__init__` re-exports, see
its `__all__`).

| module | responsibility | key public names |
|---|---|---|
| `models` | Wire models, `UtcDateTime`, problem codes and statuses, locate timeout bounds | `Device`, `DeviceList`, `LocateRequest`, `LocateResult`, `LocationReport`, `Health`, `AuthHealth`, `PushHealth`, `Problem`, `ProblemCode`, `PROBLEM_STATUS`, `PROBLEM_TYPE_BASE`, `DEFAULT_LOCATE_TIMEOUT_S`, `MIN_LOCATE_TIMEOUT_S`, `MAX_LOCATE_TIMEOUT_S` |
| `errors` | `GatewayError`, its no-response subclass, the two client-side codes | `GatewayError`, `GatewayUnreachable`, `UNREACHABLE_CODE`, `BAD_RESPONSE_CODE` |
| `client` | Async client for `health`, `devices`, `locate`; maps transport and HTTP failures to `errors` | `GatewayClient`, `DEFAULT_REQUEST_TIMEOUT_S` |

Import direction: `client` imports `errors` and `models`; `errors` and `models` import nothing
from the package.

## Public interface

- `GatewayClient.from_url(base_url, token=..., request_timeout_s=..., locate_timeout_s=...)`
  builds the httpx client (bearer header, timeouts); `base_url` must already contain `/v1`. It
  is an async context manager. Methods: `health()`, `devices(refresh=False)`,
  `locate(device_id)`. No retries, no caching.
- `GatewayError` is one class for every failure. Callers switch on the string `code`
  (a `ProblemCode` value or a client-side code) and may read `status`, `title`, `detail`.
  `GatewayUnreachable` is its subclass for "no response", with `code="unreachable"`.
- The constructor raises `ValueError` (not `GatewayError`) for a `locate_timeout_s` outside the
  `MIN_LOCATE_TIMEOUT_S`..`MAX_LOCATE_TIMEOUT_S` range: a wiring mistake.
- Enums `HealthStatus`, `AuthState`, `ReportSource`, `ReportStatus` map unknown values to
  `unknown`; `ProblemCode` is closed, but `Problem.code` is typed `str`, so a future code
  still parses.
- `UtcDateTime` serialises without microseconds; the tracker's column type
  `AwareUtcDateTime` (`findhub_tracker/domain/models.py`) is unrelated.

## One call across the boundary

How one `locate` call ends. `devices()` has the same branches without the longer read timeout.
`PROBLEM_STATUS` and the client-side codes are owned here; the gateway side of the wire is in
[`gateway.md`](gateway.md), what the tracker does with the code is column "tracker policy" in
the table below.

Derived from: `client.py` (`GatewayClient.locate`, `_send`, `_parse`, `_error_for`,
`_bad_response`), `errors.py` (`GatewayError`, `GatewayUnreachable`), `models.py`
(`DEFAULT_LOCATE_TIMEOUT_S`, `LocateRequest`), `findhub_tracker/services/poll_cycle.py`
(`PollCycle`), `findhub_tracker/domain/health.py` (`locate_policy`).

```mermaid
%% arch-check: contract-locate
sequenceDiagram
    participant P as PollCycle
    participant C as GatewayClient
    participant G as Gateway v1
    P->>C: locate device_id
    Note over C: read timeout = max of locate_timeout_s plus the 10 s margin and DEFAULT_REQUEST_TIMEOUT_S
    C->>G: POST devices/id/locate with timeout_s
    Note over G: waits at most timeout_s, 5 to 120, default 65, then answers 504 locate_timeout
    alt 200 and the body validates
        G-->>C: LocateResult JSON
        C-->>P: LocateResult
    else 200 and the body does not validate
        G-->>C: other body
        C-->>P: raise GatewayError bad_response
    else not 200 and the body is a Problem
        G-->>C: problem+json with code
        C-->>P: raise GatewayError with code and HTTP status
    else not 200 and the body is not a Problem
        G-->>C: other body
        C-->>P: raise GatewayError bad_response
    else no response, connection error or read timeout
        C-->>P: raise GatewayUnreachable, code unreachable, status None
    end
    Note over P: locate_policy of e.code, see the table below
    Note over C,G: health returns a 200 or 503 with a valid Health body. Anything else raises as above
```

The client's own read timeout is deliberately longer than the gateway's wait, so the gateway's
`locate_timeout` problem normally arrives first and the client never gives up before it.
`bad_response` and `unreachable` are minted by the client and are never on the wire.
Timeouts inside the gateway are in [`gateway.md`](gateway.md).

## Problem codes and what the tracker does with them

Derived from: `models.py` (`ProblemCode`, `PROBLEM_STATUS`), `errors.py`
(`UNREACHABLE_CODE`, `BAD_RESPONSE_CODE`), `findhub_tracker/domain/health.py`
(`LOCATE_POLICY`, `LocatePolicy`, `TRACKER_ERROR_CODE`), `findhub_tracker/services/poll_cycle.py`
(`PollCycle`). Policies, from `LocatePolicy`: `COUNT` counts towards the failure threshold;
`COUNT_AND_REFRESH` counts and makes the next device listing refresh; `ALERT_NOW` raises
`LocateFailing` at the first occurrence; `HEALTH_PATH` is not a per-device failure, the health
rules own it. Problem titles are not part of the contract.

<!-- arch-check: contract-codes -->
| code | raised by | HTTP status | tracker policy | meaning |
|---|---|---|---|---|
| `unauthorized` | [gateway](gateway.md#where-each-problem-code-is-raised) | 401 | `ALERT_NOW` | Missing or wrong bearer token |
| `device_not_found` | [gateway](gateway.md#where-each-problem-code-is-raised) | 404 | `COUNT_AND_REFRESH` | Unknown device id |
| `invalid_request` | [gateway](gateway.md#where-each-problem-code-is-raised) | 422 | `COUNT` | Bad body or parameter |
| `upstream_error` | [gateway](gateway.md#where-each-problem-code-is-raised) | 502 | `COUNT` | Google's API returned an error or answered too slowly |
| `auth_required` | [gateway](gateway.md#where-each-problem-code-is-raised) | 503 | `HEALTH_PATH` | Google login is missing or expired |
| `push_unavailable` | [gateway](gateway.md#where-each-problem-code-is-raised) | 503 | `HEALTH_PATH` | Push listener is down, the watchdog restarts it |
| `locate_timeout` | [gateway](gateway.md#where-each-problem-code-is-raised) | 504 | `COUNT` | No location reply in time; the title names the limit that fired (see [gateway](gateway.md#where-each-problem-code-is-raised)) |
| `decrypt_failed` | [gateway](gateway.md#where-each-problem-code-is-raised) | 500 | `ALERT_NOW` | Reply could not be decrypted |
| `internal_error` | [gateway](gateway.md#where-each-problem-code-is-raised) | 500 | `COUNT` | Anything else in the gateway |
| `unreachable` | client: `GatewayClient._send` raises `GatewayUnreachable` | none | `COUNT` | No response: connection error or client read timeout |
| `bad_response` | client: `_parse`, `_error_for`, `_bad_response` | status of the response | `COUNT` | A response arrived but its body is not what the API promises |
| `tracker_error` | tracker: `PollCycle` wraps an unexpected exception from one device's locate | none | `COUNT` | A bug in the tracker's own locate handling, not from the gateway |

Unknown code (a future gateway) → `COUNT` (`locate_policy`).

## Surprising or hard to follow

- `GatewayError` is the only client exception class; there are no per-code subclasses except
  `GatewayUnreachable`. The gateway's own exception is `ProblemError`, not part of the contract.
- `models` holds server-only data (`PROBLEM_STATUS`, `PROBLEM_TYPE_BASE`) that the client never
  reads.
- `tracker_error` is the tracker's code but travels in a `GatewayError`, so one `except` and one
  policy table cover it.
- `health()`: a 200 or 503 with a valid `Health` body is returned; anything else raises as in the
  branches above.

## Owner notes

(none yet: add "I don't get this part" notes here.)
