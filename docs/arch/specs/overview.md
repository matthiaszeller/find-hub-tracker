# Diagram spec: whole-system overview

Status: proposal for the owner. Checked against `dev` f19b3a1. Subsystem specs (contract,
tracker, gateway) are separate; this one covers only the picture that connects them.

## 1. Reader and questions

Reader: a developer onboarding or reviewing a PR who knows Python and Docker but not
this project. They look at it first, before any `docs/arch/<package>.md`.

Questions it answers:

1. **What runs where?** Two long-running containers, plus one-shot CLIs on the host
   (`findhub-auth`) and in the tracker container (`findhub-tracker status|history|export`).
2. **Who talks to whom, in which direction, over what?** Including the non-obvious part:
   a locate result comes back from Google over the FCM push connection, not in the
   HTTPS response.
3. **Where do secrets and data live, and who reads or writes them?** `secrets.json`
   (Google credentials; gateway only, mounted read-write), `.env` (bearer token,
   heartbeat URL; both), `tracker.db` (location history; tracker only).
4. **Where is the GPL boundary?** Which processes run `findhub_gateway` code (GPL-3.0)
   and which run only MIT code (`findhub_contract`, `findhub_tracker`).
5. **What is exposed?** The gateway has no published port; only the tracker reaches it,
   with a bearer token (`/v1/health` is open, `/devices` and `/locate` are not).
6. **Where do I start reading?** Each box names its package and entry point; the legend
   links to the subsystem map.

## 2. Diagram type and format

A C4-style **container diagram with deployment grouping** (C4 level 2: processes and
stores, grouped by where they run). Notation: Mermaid `flowchart LR` in Markdown.

- Mermaid renders on GitHub and diffs as text; the existing `docs/arch/*.md` already use it.
- Not Mermaid's `C4Container` syntax: it is still experimental, lays out poorly and
  ignores most styling on GitHub. Use a plain flowchart with C4 conventions instead:
  shape per kind (person, process, store, external system), `subgraph` per runtime place.
- GitHub disables Mermaid `click` links, so the links go in a legend table under the diagram.

## 3. Elements

| Id | Element | Kind | Label content | Why shown |
|---|---|---|---|---|
| `owner` | Owner | person | "Owner (operator)" | Starts the login, reads status; the only human |
| `auth` | `findhub-auth` | one-shot process, host | name, "gateway pkg, `auth` extra" | Only way secrets come to exist; runs outside containers |
| `chrome` | Chrome | external, host | "Chrome (selenium)" | Explains why login cannot run in the container |
| `secrets` | `data/secrets/secrets.json` | store, host bind mount | path, "Google credentials" | Most sensitive file; shared host/gateway; written by two processes |
| `env` | `.env` | store, host | "`GATEWAY_TOKEN`, `HEALTHCHECKS_URL`, settings" | The other secrets; the shared token is the trust link |
| `gw` | gateway | container, long-running | "`findhub-gateway` (FastAPI) · findhub_gateway + contract · GPL-3.0" | The only thing that talks to Google |
| `tr` | tracker | container, long-running | "`findhub-tracker run` · findhub_tracker + contract · MIT" | Polling, history, notifications |
| `cli` | tracker CLI | one-shot process in tracker container | "`findhub-tracker status/history/export`" | Second reader of the DB and of `/health`; often missed |
| `db` | `data/tracker/tracker.db` | store, host bind mount | path, "SQLite: devices, fixes" | All history; personal location data |
| `google` | Google Find Hub APIs | external system | "Google: auth, Nova, Spot (HTTPS)" | Request side of every Google call |
| `fcm` | Google FCM | external system | "FCM push (mtalk.google.com)" | Where locate results arrive; health depends on it |
| `hc` | Heartbeat endpoint | external system, optional | "Healthchecks URL (optional)" | Outside monitoring of the tracker |
| `logs` | container logs | sink | "stdout: notifications (`NOTIFIER=log`)" | Where notifications go today; makes "log only" visible |

## 4. Edges

| From → To | Transport | What flows | Label text |
|---|---|---|---|
| `owner` → `auth` | shell on host | runs login once, `--reauth` on revocation | "runs once / on revocation" |
| `auth` → `chrome` | selenium | drives the Google sign-in page | "drives sign-in" |
| `chrome` → `google` | HTTPS | account login | "login" |
| `auth` → `secrets` | file write | tokens | "writes" |
| `secrets` ↔ `gw` | bind mount, read-write | credentials in; FCM registration out | "reads; writes FCM creds" |
| `env` -.-> `gw`, `env` -.-> `tr` | compose `env_file` | settings, shared `GATEWAY_TOKEN` | "env" |
| `tr` → `gw` | HTTP on compose network, `/v1` | health, device list, locate (via `GatewayClient`) | "HTTP /v1 · Bearer token" |
| `cli` → `gw` | same | `status` only: `/v1/health` | "/v1/health" (dashed) |
| `gw` → `google` | HTTPS (aiohttp, gRPC) | token exchange, device list, locate request | "HTTPS: devices, locate request" |
| `fcm` → `gw` | persistent TLS connection opened by the gateway | encrypted location reports | "push: locate results" |
| `tr` → `db` | aiosqlite | fixes, device state, health counters | "read/write" |
| `cli` → `db` | aiosqlite | history, export | "read" (dashed) |
| `tr` → `hc` | HTTPS GET, own httpx client (no token) | ok / `/fail` ping per cycle | "ping per cycle" |
| `tr` → `logs` | logging | notification events | "notify" |
| `owner` → `cli` | `docker compose exec` | commands | "inspects" (dashed) |

## 5. Boundaries and grouping

- **Deployment is the subgraph hierarchy:** `Host` contains `data/` (both stores and
  `.env`), `findhub-auth` and Chrome, and a nested `compose network (no published ports)`
  with the two containers. The CLI sits inside the tracker container subgraph. Google, FCM
  and the heartbeat endpoint sit outside, in an `Internet` subgraph.
- **GPL boundary is a node style, not a subgraph:** it cuts across host and containers
  (`findhub-auth` and the gateway are both GPL). One `classDef gpl` (e.g. orange border) on
  `auth` and `gw`; legend: "GPL-3.0: runs findhub_gateway code. Everything else is MIT."
  Mermaid subgraphs cannot overlap, so this is the only honest way.
- **Trust boundary is an edge label:** the bearer token on `tr → gw`. A separate subgraph
  would add a box around a single edge.
- **Process boundaries:** each box is one OS process (or one external system); stores are
  cylinders.

## 6. Granularity

Rule: **processes, stores, external systems and people; no modules, no classes.** A
package appears only as text inside the process box that runs it. One edge per pair and
direction, labelled with transport and the gist of what flows. External Google services
collapse to two nodes because the direction differs (we call; they push), and that
difference explains the push watchdog and the `degraded` health state.

## 7. Not shown, and why

- Modules, layers, services, ports; `_vendor/` and upstream GoogleFindMy-HA: subsystem specs.
- Endpoints, fields, problem codes: `gateway-api.md` owns them.
- Fake backend and bare `uv run` setup: one sentence under the diagram ("dev mode: same
  picture, Google and FCM replaced by demo devices").
- Dev-time scripts (`sync_fork.py`, `capture_fixtures.py`), tests, CI; compose health
  check, `depends_on`, restart policy, watchdog self-exit; settings other than `.env` secrets.
- Ordering of a poll cycle: a static diagram cannot show it (see open question 1).

## 8. Size budget and layout

At most 14 nodes and 18 edges (the tables above: 13 and 16). `flowchart LR`: owner and host
on the left, compose network in the middle, Internet on the right. Labels at most ~6 words;
anything longer goes in the legend.

## 9. Source of truth and upkeep

| Element / edge | Derived from |
|---|---|
| containers, mounts, env, no ports | `compose.yaml` |
| what each image contains, no `auth` extra, licences | `packages/*/Dockerfile`, `packages/*/pyproject.toml` (`license`, `[project.scripts]`, `auth` extra) |
| `findhub-auth`, Chrome, writes secrets | `packages/gateway/src/findhub_gateway/app/auth_cli.py`, `google/login.py` |
| gateway → Google, FCM → gateway, secrets rw | `google/session.py`, `google/fcm.py`, `app/wiring.py` |
| bearer token, open `/health` | `findhub_gateway/api/routes.py`, `api/security.py` |
| tracker → gateway, heartbeat, notifier, DB | `findhub_tracker/app/wiring.py`, `adapters/heartbeat.py`, `adapters/log_notifier.py`, `persistence/database.py` |
| CLI → DB, CLI → `/health` | `findhub_tracker/app/cli.py` |
| GPL boundary | `CLAUDE.md` invariants, `packages/tracker/.importlinter` (`no-gateway`), `packages/tracker/Dockerfile` |

- File: `docs/arch/overview.md` = the diagram, a 3-column legend (node, one line, link to
  `docs/arch/<package>.md` and its entry-point module), a "checked against <commit>" line.
- The subsystem pages link back to it in their first line. `CLAUDE.md` and `README.md`
  list it first among the design docs.
- Update it in the same PR as any change to `compose.yaml`, a Dockerfile, a
  `[project.scripts]` entry, a new adapter (outbound connection) or a new store.

## 10. Open questions for the owner

1. **Second diagram: an end-to-end sequence of one poll cycle** (tracker → gateway →
   Google; FCM → gateway → tracker → DB → notifier → heartbeat)? It shows what the static
   view cannot: order, and that the locate answer comes by push. *Recommendation: yes,
   `sequenceDiagram`, ≤ 8 participants, in the same file, unless the gateway spec already
   has the locate-by-push sequence; then link to it and keep only the tracker-side half.*
2. **Show `.env` as a node?** It adds one node and two edges but answers "where do the
   secrets live". *Recommendation: yes.*
3. **Show notifications as a `logs` sink while only `NOTIFIER=log` exists?** *Recommendation:
   yes, labelled with the setting, so a future notifier is an obvious edge to add.*
4. **Two Google nodes or one?** *Recommendation: two (request side and FCM push), see §6.*

## Sketch (not the final diagram)

```text
flowchart LR
  owner([Owner])
  subgraph Host
    auth[findhub-auth]:::gpl --> chrome[Chrome]
    secrets[(secrets.json)]  env[(.env)]  db[(tracker.db)]
    subgraph compose["compose network · no published ports"]
      gw[gateway · findhub-gateway]:::gpl
      subgraph trc[tracker container]
        tr[findhub-tracker run]
        cli[findhub-tracker status/history/export]
      end
    end
  end
  subgraph Internet
    google[Google APIs]  fcm[Google FCM]  hc[Healthchecks]
  end
  owner -- runs once --> auth;  owner -. inspects .-> cli
  auth -- writes --> secrets;  secrets <-- rw --> gw;  chrome -- login --> google
  env -.-> gw;  env -.-> tr
  tr -- "HTTP /v1 · Bearer" --> gw;  cli -. /v1/health .-> gw
  gw -- "HTTPS: devices, locate" --> google;  fcm -- "push: results" --> gw
  tr -- r/w --> db;  cli -. read .-> db;  tr -- ping --> hc;  tr -- notify --> logs[stdout]
```
