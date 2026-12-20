# Diagram spec: `contract` (`packages/contract`, `findhub_contract`)

State: `dev` f19b3a1. Spec only, no diagrams. Derived from code; `docs/arch/contract.md` is
partly stale (module names `service`, `rules` and `cli` from before R09) and is not a source.

## Verdict: one compact diagram + one table, no class diagram

The package has 4 flat modules (`models`, `errors`, `client`, `__init__`) and one way out of it:
an HTTP call from the tracker to the gateway. A module or class diagram would add nothing to
the 4-row table in the map. Its wire shapes are already shown as JSON in `gateway-api.md`.
What a reviewer cannot see in one file is **what happens at the boundary**: how long each side
waits, and how every failure turns into one `code` string the tracker switches on. Three
modules plus the gateway's handlers and the tracker's policy take part in that. So:

- **D1**: sequence diagram of one call across the boundary (locate), with timeouts and outcomes.
- **T1**: one table, from code to policy. A table is better than a diagram for 12 rows × 5
  columns, and it diffs line by line.

Both go in one section, "Boundary", of `docs/arch/contract.md` (inline Mermaid, renders on GitHub).

## D1: one call across the boundary (sequence diagram)

**Reader and questions** (new contributor; reviewer of a client, route or policy change):
1. Which layers wait during a locate, and why does the gateway's `locate_timeout` arrive
   before the client's own timeout?
2. What can `GatewayClient.locate` return or raise, and what decides which?
3. Where does `bad_response` come from, and where does `unreachable` come from? Neither is
   ever on the wire.
4. Why does `health()` return on a 503, while `devices()` and `locate()` raise on one?
5. Where does the code string leave the contract and become tracker policy?

**Notation**: Mermaid `sequenceDiagram`. Each outcome is an `alt` branch. Timeouts go in
`Note over` (it shows nesting better than labels on arrows).

**Participants (3)**: `PollCycle` (tracker), `GatewayClient` (contract), `Gateway /v1`
(gateway HTTP edge, shown as a black box). httpx is not a participant: its failures show up
as one branch.

**Messages and labels**:
- `PollCycle → GatewayClient`: `locate(device_id)`
- `GatewayClient → Gateway`: `POST devices/{quoted id}/locate {timeout_s}`. Note: read
  timeout = `max(locate_timeout_s + 10, base read)` (`client.py:154-160`).
- Note over Gateway: "waits ≤ `timeout_s` (5–120, default 65), else `locate_timeout` 504".
  Link to the gateway diagram for coalescing and the semaphore.
- `alt` branches, each ending in a return or a raise to `PollCycle`:
  1. `200` + valid body → `LocateResult`
  2. `200` + body that does not validate → `GatewayError("bad_response", status=200)`
  3. non-200 + `Problem` body → `GatewayError(problem.code, status=HTTP status)`
  4. non-200 + body that is not a problem → `GatewayError("bad_response")`
  5. no response (connection error, read timeout) → `GatewayUnreachable` (`code="unreachable"`, `status=None`)
- Final self-note on `PollCycle`: `locate_policy(e.code)`, see T1 and the tracker diagram.
- One side note: "`health()`: a 503 with a valid `Health` body is **returned**; only a 503
  with a problem body raises" (`client.py:108`).

**Granularity**: public names, plus the three private helpers that decide the outcome,
grouped as a single "parse/map" step (`_send`, `_parse`, `_error_for`). No fields except
`code` and `status`. Show the timeout numbers with their constant names.

**Not shown**: `devices()` (same branches as locate, no extra timeout), `from_url` and the
bearer header (wiring: the overview covers it), the gateway's internals (`ProblemError`,
`LocateService`, the vendored code: gateway diagram), the tracker's health state machine
(tracker diagram), `UtcDateTime` and the open enums (map text, not flow).

**Size budget**: 3 participants, ≤ 16 messages or notes, 5 `alt` branches. Fits one screen.

**Sketch** (not final):
```
sequenceDiagram
  participant P as PollCycle (tracker)
  participant C as GatewayClient
  participant G as Gateway /v1
  P->>C: locate(device_id)
  Note over C: read timeout = max(locate_timeout_s + 10, base)
  C->>G: POST devices/{id}/locate {timeout_s}
  Note over G: waits ≤ timeout_s, else 504 locate_timeout
  alt 200, valid body
    G-->>C: LocateResult JSON
    C-->>P: LocateResult
  else 200, body does not validate
    C-->>P: raise GatewayError("bad_response")
  else 4xx/5xx with Problem body
    G-->>C: problem+json {code}
    C-->>P: raise GatewayError(code, status)
  else 4xx/5xx without a problem body
    C-->>P: raise GatewayError("bad_response")
  else no response / read timeout
    C-->>P: raise GatewayUnreachable ("unreachable")
  end
  Note over P: locate_policy(e.code), see T1
```

## T1: code → origin → HTTP → tracker policy (table)

**Questions**: Which codes exist, and which side mints each one? Which HTTP status goes with
each? What does the tracker do on each (`COUNT`, `COUNT_AND_REFRESH`, `ALERT_NOW`, `HEALTH_PATH`)?
What happens to an unknown future code?

**Columns**: `code` | minted by (gateway / contract client / tracker) | HTTP status |
`LocatePolicy` | meaning (one phrase).
**Rows (12)**: the 9 `ProblemCode` values, then `unreachable` and `bad_response` (client),
then `tracker_error` (tracker, `domain/health.py:42`). Footer row: "any other code → `COUNT`"
(`domain/health.py:63-65`).

**Not shown**: problem titles (`findhub_gateway/errors.py`, not part of the contract) and
which gateway module raises each code (gateway diagram).

**Size budget**: 12 rows + footer. Replaces the "What the tracker should do" column of
`gateway-api.md` as a description of what the code does. That column stays as the intended
behaviour.

## Source of truth and upkeep

| Element | Derived from |
|---|---|
| Codes, HTTP statuses | `models.py:112-140` (`ProblemCode`, `PROBLEM_STATUS`) |
| Client-side codes | `errors.py:5-6`, `GatewayError` `errors.py:9`, `GatewayUnreachable` `errors.py:52` |
| Branches, timeouts | `client.py:25-26` (constants), `:93-114` (health), `:135-167` (locate), `:169-200` (`_send`), `:218-251` |
| Locate bounds | `models.py:17-19`, `LocateRequest` `models.py:183` |
| Gateway side | `api/problems.py:17-53`, `api/routes.py:33,46`, `services/locate.py:77,111` |
| Tracker side | `domain/health.py:42-65`, `services/poll_cycle.py:134-150`, `app/wiring.py:32` |

Update both D1 and T1 in the same change as any edit to `ProblemCode`, `PROBLEM_STATUS`,
`errors.py`, the timeout logic in `client.py`, or `LOCATE_POLICY`. The reviewer checks
this; no generator (12 rows do not justify one).

**Links**: the overview shows the contract as the one edge from tracker to gateway (HTTP +
the GPL boundary) and links to D1. The gateway diagram starts at `Gateway /v1` and links back
for the wire outcomes. The tracker diagram shows `PollCycle` → `HealthRules`
and links to T1 instead of copying the policy mapping.

## Open questions for the owner

1. **Where does T1 live?** It is half contract (codes, statuses) and half tracker
   (`LOCATE_POLICY`). *Recommend*: in `contract.md`, because it is the one place where codes
   meet policy. The tracker diagram links to it.
2. **Add a wire-model class diagram (D2)?** It would show `Health{AuthHealth, PushHealth}`,
   `DeviceList[Device]`, `LocateResult[LocationReport]`, and mark which enums are open.
   *Recommend*: no. `gateway-api.md` JSON plus one sentence in the map on open enums versus the
   closed `ProblemCode` covers it. Revisit if the wire models grow.
3. **Rewrite the stale parts of `docs/arch/contract.md`** (module names from before R09)
   at the same time as the diagrams? *Recommend*: yes, as part of the same docs change.
   Otherwise D1 will sit next to a text that contradicts it.
