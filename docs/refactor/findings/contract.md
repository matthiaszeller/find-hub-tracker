# Findings: `contract` (`packages/contract/src/findhub_contract/`)

Refactor v2, step D. State: `dev` f28efcf. Judged against `docs/code-style.md` (v1 and owner
decisions), using the map `docs/arch/contract.md` and the HTTP contract
`docs/rewrite/gateway-api.md`, which must not change. This page also covers how the contract is
used across packages: the gateway as server, the tracker as client.

## 1. Summary

| id | title | kind | severity | cost |
|---|---|---|---|---|
| C-01 | Per-code exception classes nobody uses; the tracker works on `.code` strings | cross-package | medium | M |
| C-02 | `GatewayClient` builds its own httpx client, and the tracker wraps it in a pass-through `GatewaySource` | cross-package | medium | M |
| C-03 | No round-trip test of the gateway app through `GatewayClient` | cross-package | medium | S |
| C-04 | Same names for different things across packages (`GatewayError`, `UtcDateTime`, `AuthRequired`) | cross-package | low | S |
| C-05 | An out-of-range locate timeout escapes as `pydantic.ValidationError` and fails every cycle; `0` silently becomes 65 | bug | medium | S |

By severity: high 0, medium 4, low 1.

## 2. Layout

No change. Four modules (`__init__`, `models`, `errors`, `client`), each with one stated
responsibility, all under the ~250-line soft limit except `models` (293 lines, mostly
docstrings of plain models; not worth splitting). Rubric §1 lets a package this small stay flat,
and it already has the one `errors.py` that §5 asks for. Everything is imported from the package
root, as §1 asks.

Checked and not raised as findings:
- `PROBLEM_STATUS` and `PROBLEM_TYPE_BASE` are only read by the gateway, but they are the
  contract's own code-to-status table (`gateway-api.md` "Errors"), so they belong here.
- The open enums vs. the closed `ProblemCode` with `Problem.code: str` are deliberate: unknown
  codes still parse, as the versioning rule in `gateway-api.md` requires.
- Wire datetimes keep whole seconds only (`models.py:48`). `gateway-api.md` shows that format and
  `test_models.py` pins it, so this is a decision, not a bug.

## 3. Findings

### C-01 Per-code exception classes nobody uses; the tracker works on `.code` strings

- **Kind:** cross-package (contract `errors`, tracker `service`/`rules`). **Severity:** medium.
- **Evidence:** `errors.py:51-84` defines nine subclasses, one per `ProblemCode`, and
  `errors.py:103-127` maps code to class (`_BY_CODE`, `error_from_problem`). No production code
  catches any of them. The tracker catches the base class and reads the string:
  `tracker/service.py:113-115,136-138,240-241`, and `tracker/rules.py:22-31` keeps sets of code
  strings. The subclasses appear only in tests (`contract/tests/test_client.py:73`,
  `tracker/tests/test_source.py:71`). As a result, `_BY_CODE` is a second code table next to
  `PROBLEM_STATUS` (`models.py:130`), and the gateway keeps a third (`gateway/errors.py:8-18`).
  `GatewayUnreachable` also covers responses that did arrive but have an unexpected body
  (`client.py:92,194,216`), and the error's `status` comes from the problem body, not the HTTP
  response (`errors.py:127`).
- **Rubric:** §2 (no class without a use; one concept, one definition) and §4 (names say what
  they hold: "unreachable" is wrong for a response that arrived).
- **Proposed change:** keep two classes: `GatewayError(code, *, status, title, detail)` for
  every problem response, and `GatewayUnreachable` for when no usable response arrived. Remove
  the nine subclasses, `_BY_CODE` and `error_from_problem`; `_error_for` builds `GatewayError`
  directly. Take `status` from `response.status_code`. Shrink `__all__` to match. The class
  docstring should say that callers switch on `code`, which is what the tracker already does.
  Owner choice: either keep using code `unreachable` for a body that does not parse, or give
  that case its own client-side code, e.g. `bad_response`, and add it to the tracker's
  `_COUNTED_CODES` (`rules.py:22`). The alternative, switching the tracker to
  `except LocateTimeout` and keeping the subclasses, makes the code sets in `rules.py` harder to
  write, so I don't recommend it.
- **Cost:** M (contract errors and client, the tests in both packages, the tracker's `__all__`
  imports).
- **Behaviour impact:** no wire change. Changes to the client's Python API: it raises
  `GatewayError` instead of the subclasses, and `status` is the HTTP status. If the
  `bad_response` option is chosen, the code in alerts and logs changes from `unreachable` for
  that case. `test_every_problem_code_maps_to_its_exception` is meant to change: it should then
  assert `code` and `status`, not the class.

### C-02 `GatewayClient` builds its own httpx client, and the tracker wraps it in a pass-through `GatewaySource`

- **Kind:** cross-package (contract `client`, tracker `source`/`cli`). **Severity:** medium.
- **Evidence:** `client.py:35-58` constructs `httpx.AsyncClient` itself. Its `transport`
  parameter exists only for tests (`client.py:41,49`). `client.py:169-173` has two code paths
  only to avoid passing `timeout=None`. In the tracker, `cli.py:127-128` opens a second
  `httpx.AsyncClient` for the heartbeat, and `cli.py:146-150` opens a third. `source.py:24-41`
  `GatewaySource` only forwards the three calls and adds a single thing, the locate timeout.
  It also subclasses the `LocationSource` Protocol (`source.py:24`). `locate(timeout_s=None)`
  (`client.py:114`) exists only so that `GatewaySource` can pass the value.
- **Rubric:** §3 (httpx: "one client per service, injected"), §2 (put the one extra thing on
  the original, never write a pass-through wrapper, never subclass a Protocol), and §1 (objects
  get their collaborators passed in).
- **Proposed change:** `GatewayClient(http: httpx.AsyncClient, base_url: str, *, token=None,
  request_timeout_s=..., locate_timeout_s=DEFAULT_LOCATE_TIMEOUT_S)`. It joins paths onto its
  own `base_url` and sends `Authorization` and `timeout` with **each request**. The bearer header
  must not be a default header of the shared client, because the heartbeat uses the same client
  for a third-party URL and the token would go there too. Validate `locate_timeout_s` once in
  `__init__` (see C-05). `locate(device_id)` no longer takes a timeout. The wiring in `cli.py`
  creates one `httpx.AsyncClient` and passes it to both `GatewayClient` and `Heartbeat`.
  Delete `GatewaySource`. `GatewayClient` then fits `LocationSource` by its shape. Whether that
  Protocol stays as a test seam is up to the tracker review: `tests/fakes.py:55`
  `FakeSource` uses it, and the reason belongs in its docstring. Tests replace `transport=`
  with an `httpx.AsyncClient(transport=MockTransport(...))`.
- **Cost:** M (client, `source.py`, `cli.py` wiring, `test_client.py`, `test_source.py`).
- **Behaviour impact:** none on the wire: same URLs, header, body and timeouts. The tracker's
  `status` command uses a short health timeout (`cli.py:148`); it can keep it by passing its own
  `request_timeout_s`.

### C-03 No round-trip test of the gateway app through `GatewayClient`

- **Kind:** cross-package (tests). **Severity:** medium.
- **Evidence:** each half of the contract is tested against its own idea of the other half. The
  gateway API tests read raw JSON (`gateway/tests/test_api_auth.py:25`,
  `test_api_health.py:32-41`, `test_api_locate.py:39,45`). The contract client tests use hand-written
  `MockTransport` bodies (`contract/tests/test_client.py`). No test sends a `GatewayClient`
  request to `create_app` (`gateway/api.py:37`). C-01 and C-02 change the client, so they need
  that test to be safe.
- **Rubric:** §7 (behaviour-pinning tests for the HTTP contract).
- **Proposed change:** add one gateway test module, e.g. `gateway/tests/test_contract_roundtrip.py`.
  The gateway may import the contract, but the tracker may not. The test drives
  `create_app(settings, FakeBackend)` through `GatewayClient` over `httpx.ASGITransport` and
  covers: health 200 and 503 (both return `Health`), devices `auth_required` (503 with a problem
  body), locate ok, empty reports, `device_not_found`, `invalid_request` and `unauthorized` with
  a token. Land it **before** C-01 and C-02.
- **Cost:** S.
- **Behaviour impact:** none (adds a pinning test).

### C-04 Same names for different things across packages

- **Kind:** cross-package (naming). **Severity:** low.
- **Evidence:** `findhub_contract.GatewayError` (`errors.py:10`) is the error the client
  receives. `findhub_gateway.errors.GatewayError` (`gateway/errors.py:21`) is the error the
  server raises to render a problem: a different type with a different `code` type and different
  constructor arguments. The contract's `UtcDateTime` (`models.py:53`, a pydantic type) shares
  its name with the tracker's `db.UtcDateTime` (`tracker/db.py:28`, an SQLAlchemy column type).
  The contract exception `AuthRequired` shares its name with the tracker event
  `domain.AuthRequired` (`tracker/domain.py:82`).
- **Rubric:** §4 (names say what they hold) and the rubric's test: a reader can follow a
  module without opening three others.
- **Proposed change:** rename the gateway's class to `ProblemError`: it holds a problem to
  render, and `problem_response(err: ProblemError)` reads naturally. Give the tracker's column
  type a column name, e.g. `UtcDateTimeColumn`, in the SQLModel phase that rewrites `db.py`
  anyway. `AuthRequired` disappears with C-01.
- **Cost:** S (rename only).
- **Behaviour impact:** none.

## 4. Bugs

### C-05 An out-of-range locate timeout escapes as `pydantic.ValidationError` and fails every cycle

- **Kind:** bug. **Severity:** medium.
- **Evidence:** `TrackerSettings.locate_timeout_s` has no bounds (`tracker/settings.py:20`).
  The contract exports `MIN_/MAX_LOCATE_TIMEOUT_S` (`models.py:18-19`), but nothing outside the
  contract uses them. `GatewayClient.locate` builds `LocateRequest(timeout_s=...)`
  (`client.py:136`), which raises `pydantic.ValidationError` for values outside 5–120. That is
  not a `GatewayError`, so `_locate_all` does not catch it (`tracker/service.py:240`). The
  `TaskGroup` cancels the other locates and raises an `ExceptionGroup`, and `run_forever` logs
  "cycle failed" and pings the heartbeat as failed (`tracker/service.py:190-193`). With
  `LOCATE_TIMEOUT_S=200`, every cycle fails this way: there are no per-device events and no
  alert says why. Separately, `timeout_s or DEFAULT_LOCATE_TIMEOUT_S` (`client.py:135`) turns
  `0` into 65 instead of rejecting it. This breaks the contract client's promise
  (`client.py` module docstring) that every failure is a `GatewayError`.
- **Rubric:** §5 (exceptions are translated once, where they can be handled; tuning constants
  in settings with their limits).
- **Proposed change:** use
  `Field(DEFAULT_LOCATE_TIMEOUT_S, ge=MIN_LOCATE_TIMEOUT_S, le=MAX_LOCATE_TIMEOUT_S)` on the
  tracker setting, so a bad value stops the tracker at startup. In the client, check
  `is None`, not falsiness. With C-02, the client validates the timeout once in `__init__`
  and raises `ValueError`, a programming error at wiring time and not a gateway failure. Without
  C-02, catch `ValidationError` in `locate` and raise `ValueError`. Update the `Raises:`
  section of the docstring.
- **Cost:** S.
- **Behaviour impact:** the tracker refuses to start when `LOCATE_TIMEOUT_S` is outside 5–120
  (today it starts and every cycle fails). `locate(timeout_s=0)` raises instead of using 65.
  Nothing changes on the wire.

## Triage (owner, 2026-12-19)

All findings accepted. Phases in [../plan.md](../plan.md).

| id | decision | phase |
|---|---|---|
| C-01 | accepted; a body that arrived but does not parse gets client-side code `bad_response` | R05 |
| C-02 | accepted; `GatewaySource` deleted (no Protocol seam), the gateway and heartbeat do not share an httpx client | R05 |
| C-03 | accepted; lands first as a safety net | R01 |
| C-04 | accepted; gateway's exception renamed `ProblemError` | R05 |
| C-05 | accepted; fixed before the refactor | R02 |
