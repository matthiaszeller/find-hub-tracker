# Architecture metrics (before refactor, dev 2314ac5)

Regenerate: `uv run python scripts/arch_stats.py --label LABEL > docs/refactor/FILE.md`

## Before and after (refactor v2)

After numbers: [after.md](after.md) (dev `a5d01e3`, same script).

| | before (`2314ac5`) | after (`a5d01e3`) |
| --- | --- | --- |
| contract source lines (modules) | 569 (4) | 543 (4) |
| gateway source lines (modules) | 1233 (19) | 1576 (29) |
| tracker source lines (modules) | 1148 (12) | 1447 (27) |
| test lines, all packages | 3627 | 5089 |
| functions over 50 lines | 3 | 0 |
| functions with more than 5 parameters | 1 | 0 |
| highest complexity (this script) | 15, tracker `run_cycle` | 14, gateway `PushWatchdog.check_once` |
| import cycles | none | none |
| import-linter contracts | 0 | 9 (5 gateway, 4 tracker), all kept |
| lint ignores in source and scripts | several | none (one per-test-file set) |

Reading it:
- Source grew by about 600 lines. Most of it is structure the rubric asked for (layer
  subpackages with `__init__` exports, one wiring module per service, `errors.py`, the login
  module out of the CLI) and the fixed bugs and bounds (R02–R04, R12, R16). The vendored code is
  unchanged.
- No function is long or wide any more. The worst one before, the tracker's 82-line
  `run_cycle`, is now `PollCycle` with no method over complexity 6.
- Two functions still score above the rubric's 10 with this script: `PushWatchdog.check_once`
  (14) and `detect_movement` (13). Ruff's `C901` (max 10) passes on both because mccabe counts
  boolean operators differently; both are flat decision lists that read top-down. Left as is.

## 1. Size

| package | modules | source lines | test lines |
| --- | --- | --- | --- |
| contract | 4 | 569 | 254 |
| gateway | 19 | 1233 | 2347 |
| tracker | 12 | 1148 | 1026 |

Vendored Google code (`findhub_gateway._vendor`, collapsed): 33357 non-blank lines.

### contract

| module | lines | functions | classes |
| --- | --- | --- | --- |
| `__init__` | 89 | 0 | 0 |
| `client` | 176 | 11 | 1 |
| `errors` | 88 | 3 | 11 |
| `models` | 216 | 3 | 16 |

### gateway

| module | lines | functions | classes |
| --- | --- | --- | --- |
| `__init__` | 8 | 0 | 0 |
| `api` | 108 | 9 | 0 |
| `auth_cli` | 125 | 8 | 0 |
| `backend` | 16 | 6 | 1 |
| `devices` | 59 | 4 | 1 |
| `errors` | 39 | 2 | 1 |
| `fake` | 83 | 12 | 2 |
| `google` | 5 | 0 | 0 |
| `google.adapter` | 114 | 10 | 1 |
| `google.bootstrap` | 70 | 2 | 0 |
| `google.errors` | 68 | 2 | 0 |
| `google.fcm` | 99 | 14 | 2 |
| `google.mapping` | 84 | 6 | 0 |
| `google.session` | 74 | 8 | 1 |
| `health` | 13 | 1 | 0 |
| `locate` | 79 | 7 | 1 |
| `push` | 130 | 12 | 3 |
| `server` | 34 | 4 | 0 |
| `settings` | 25 | 0 | 1 |

### tracker

| module | lines | functions | classes |
| --- | --- | --- | --- |
| `__init__` | 3 | 0 | 0 |
| `cli` | 230 | 16 | 0 |
| `db` | 95 | 4 | 1 |
| `domain` | 104 | 2 | 9 |
| `geo` | 18 | 1 | 0 |
| `heartbeat` | 19 | 2 | 1 |
| `notify` | 88 | 4 | 3 |
| `rules` | 185 | 8 | 1 |
| `service` | 252 | 14 | 2 |
| `settings` | 22 | 0 | 1 |
| `source` | 28 | 7 | 2 |
| `store` | 104 | 12 | 1 |

## 2. Internal imports

### contract

| module | imports (same package) | imports (other workspace) |
| --- | --- | --- |
| `__init__` | `client`, `errors`, `models` | - |
| `client` | `errors`, `models` | - |
| `errors` | `models` | - |
| `models` | - | - |

Import cycles: none

```mermaid
flowchart LR
    n___init__["__init__"]
    n_client["client"]
    n_errors["errors"]
    n_models["models"]
    n___init__ --> n_client
    n___init__ --> n_errors
    n___init__ --> n_models
    n_client --> n_errors
    n_client --> n_models
    n_errors --> n_models
```

### gateway

| module | imports (same package) | imports (other workspace) |
| --- | --- | --- |
| `__init__` | - | - |
| `api` | `__init__`, `backend`, `devices`, `errors`, `health`, `locate`, `push`, `settings` | `findhub_contract` |
| `auth_cli` | `google.adapter`, `google.bootstrap`, `google.session` | `findhub_contract` |
| `backend` | `push` | `findhub_contract` |
| `devices` | `backend`, `errors` | `findhub_contract` |
| `errors` | - | `findhub_contract` |
| `fake` | `errors`, `push` | `findhub_contract` |
| `google` | - | - |
| `google.adapter` | `errors`, `google.bootstrap`, `google.errors`, `google.fcm`, `google.mapping`, `google.session`, `push`, `settings` | `findhub_contract` |
| `google.bootstrap` | - | - |
| `google.errors` | `errors`, `google.bootstrap`, `google.session` | `findhub_contract` |
| `google.fcm` | `google.bootstrap`, `google.session`, `push` | - |
| `google.mapping` | - | `findhub_contract` |
| `google.session` | `google.bootstrap` | `findhub_contract` |
| `health` | `push` | `findhub_contract` |
| `locate` | `backend`, `devices`, `errors`, `push` | `findhub_contract` |
| `push` | `settings` | `findhub_contract` |
| `server` | `api`, `backend`, `fake`, `google.adapter`, `settings` | - |
| `settings` | - | - |

Import cycles: none

```mermaid
flowchart LR
    n___init__["__init__"]
    n_api["api"]
    n_auth_cli["auth_cli"]
    n_backend["backend"]
    n_devices["devices"]
    n_errors["errors"]
    n_fake["fake"]
    n_google["google"]
    n_google_adapter["google.adapter"]
    n_google_bootstrap["google.bootstrap"]
    n_google_errors["google.errors"]
    n_google_fcm["google.fcm"]
    n_google_mapping["google.mapping"]
    n_google_session["google.session"]
    n_health["health"]
    n_locate["locate"]
    n_push["push"]
    n_server["server"]
    n_settings["settings"]
    n_api --> n___init__
    n_api --> n_backend
    n_api --> n_devices
    n_api --> n_errors
    n_api --> n_health
    n_api --> n_locate
    n_api --> n_push
    n_api --> n_settings
    n_auth_cli --> n_google_adapter
    n_auth_cli --> n_google_bootstrap
    n_auth_cli --> n_google_session
    n_backend --> n_push
    n_devices --> n_backend
    n_devices --> n_errors
    n_fake --> n_errors
    n_fake --> n_push
    n_google_adapter --> n_errors
    n_google_adapter --> n_google_bootstrap
    n_google_adapter --> n_google_errors
    n_google_adapter --> n_google_fcm
    n_google_adapter --> n_google_mapping
    n_google_adapter --> n_google_session
    n_google_adapter --> n_push
    n_google_adapter --> n_settings
    n_google_errors --> n_errors
    n_google_errors --> n_google_bootstrap
    n_google_errors --> n_google_session
    n_google_fcm --> n_google_bootstrap
    n_google_fcm --> n_google_session
    n_google_fcm --> n_push
    n_google_session --> n_google_bootstrap
    n_health --> n_push
    n_locate --> n_backend
    n_locate --> n_devices
    n_locate --> n_errors
    n_locate --> n_push
    n_push --> n_settings
    n_server --> n_api
    n_server --> n_backend
    n_server --> n_fake
    n_server --> n_google_adapter
    n_server --> n_settings
```

### tracker

| module | imports (same package) | imports (other workspace) |
| --- | --- | --- |
| `__init__` | - | - |
| `cli` | `domain`, `heartbeat`, `notify`, `service`, `settings`, `source`, `store` | `findhub_contract` |
| `db` | - | - |
| `domain` | - | `findhub_contract` |
| `geo` | - | - |
| `heartbeat` | - | - |
| `notify` | `domain`, `settings` | - |
| `rules` | `domain`, `geo` | `findhub_contract` |
| `service` | `domain`, `heartbeat`, `notify`, `rules`, `settings`, `source`, `store` | `findhub_contract` |
| `settings` | - | `findhub_contract` |
| `source` | - | `findhub_contract` |
| `store` | `db`, `domain` | - |

Import cycles: none

```mermaid
flowchart LR
    n___init__["__init__"]
    n_cli["cli"]
    n_db["db"]
    n_domain["domain"]
    n_geo["geo"]
    n_heartbeat["heartbeat"]
    n_notify["notify"]
    n_rules["rules"]
    n_service["service"]
    n_settings["settings"]
    n_source["source"]
    n_store["store"]
    n_cli --> n_domain
    n_cli --> n_heartbeat
    n_cli --> n_notify
    n_cli --> n_service
    n_cli --> n_settings
    n_cli --> n_source
    n_cli --> n_store
    n_notify --> n_domain
    n_notify --> n_settings
    n_rules --> n_domain
    n_rules --> n_geo
    n_service --> n_domain
    n_service --> n_heartbeat
    n_service --> n_notify
    n_service --> n_rules
    n_service --> n_settings
    n_service --> n_source
    n_service --> n_store
    n_store --> n_db
    n_store --> n_domain
```

## 3. Third-party imports

### contract

| module | third-party (top-level import name) |
| --- | --- |
| `__init__` | - |
| `client` | `httpx`, `pydantic` |
| `errors` | - |
| `models` | `pydantic` |

### gateway

| module | third-party (top-level import name) |
| --- | --- |
| `__init__` | - |
| `api` | `fastapi` |
| `auth_cli` | `aiohttp` |
| `backend` | - |
| `devices` | - |
| `errors` | `fastapi` |
| `fake` | - |
| `google` | - |
| `google.adapter` | - |
| `google.bootstrap` | - |
| `google.errors` | `aiohttp` |
| `google.fcm` | - |
| `google.mapping` | - |
| `google.session` | `aiohttp` |
| `health` | - |
| `locate` | - |
| `push` | - |
| `server` | `uvicorn` |
| `settings` | `pydantic`, `pydantic_settings` |

### tracker

| module | third-party (top-level import name) |
| --- | --- |
| `__init__` | - |
| `cli` | `httpx` |
| `db` | `sqlalchemy` |
| `domain` | - |
| `geo` | - |
| `heartbeat` | `httpx` |
| `notify` | - |
| `rules` | - |
| `service` | - |
| `settings` | `pydantic`, `pydantic_settings` |
| `source` | - |
| `store` | `sqlalchemy` |

## 4. Complexity

### Top 20 by cyclomatic complexity

| location | function | complexity | lines | params |
| --- | --- | --- | --- | --- |
| `packages/tracker/src/findhub_tracker/service.py:91` | `run_cycle` | 15 | 82 | 1 |
| `packages/gateway/src/findhub_gateway/google/errors.py:27` | `map_exception` | 13 | 55 | 3 |
| `packages/gateway/src/findhub_gateway/push.py:94` | `check_once` | 13 | 32 | 0 |
| `packages/tracker/src/findhub_tracker/rules.py:34` | `movement` | 13 | 40 | 5 |
| `packages/gateway/src/findhub_gateway/google/adapter.py:86` | `locate` | 10 | 28 | 2 |
| `packages/tracker/src/findhub_tracker/cli.py:182` | `_resolve` | 9 | 14 | 2 |
| `packages/tracker/src/findhub_tracker/rules.py:110` | `on_cycle_health` | 9 | 46 | 3 |
| `packages/tracker/src/findhub_tracker/service.py:202` | `_probe_until` | 9 | 22 | 3 |
| `packages/gateway/src/findhub_gateway/google/bootstrap.py:30` | `load_fork` | 8 | 44 | 2 |
| `packages/tracker/src/findhub_tracker/notify.py:50` | `notification_for` | 8 | 48 | 1 |
| `packages/gateway/src/findhub_gateway/devices.py:36` | `list` | 7 | 24 | 1 |
| `packages/gateway/src/findhub_gateway/google/mapping.py:77` | `report_from_row` | 7 | 25 | 1 |
| `packages/tracker/src/findhub_tracker/cli.py:157` | `_status` | 7 | 23 | 3 |
| `packages/tracker/src/findhub_tracker/cli.py:231` | `_export` | 7 | 23 | 2 |
| `packages/gateway/src/findhub_gateway/fake.py:80` | `locate` | 6 | 24 | 2 |
| `packages/gateway/src/findhub_gateway/google/mapping.py:52` | `device_from_row` | 6 | 23 | 2 |
| `packages/gateway/src/findhub_gateway/google/session.py:23` | `read_auth_state` | 6 | 24 | 1 |
| `packages/tracker/src/findhub_tracker/cli.py:215` | `_history` | 6 | 14 | 2 |
| `packages/tracker/src/findhub_tracker/rules.py:157` | `_unhealthy` | 6 | 9 | 3 |
| `packages/tracker/src/findhub_tracker/rules.py:179` | `on_locate_error` | 6 | 32 | 4 |

### Functions over 50 lines

| location | function | complexity | lines | params |
| --- | --- | --- | --- | --- |
| `packages/gateway/src/findhub_gateway/api.py:37` | `create_app` | 3 | 91 | 3 |
| `packages/tracker/src/findhub_tracker/service.py:91` | `run_cycle` | 15 | 82 | 1 |
| `packages/gateway/src/findhub_gateway/google/errors.py:27` | `map_exception` | 13 | 55 | 3 |

### Functions with more than 5 parameters (excluding self/cls)

| location | function | complexity | lines | params |
| --- | --- | --- | --- | --- |
| `packages/tracker/src/findhub_tracker/service.py:69` | `__init__` | 1 | 21 | 6 |
