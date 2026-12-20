# Architecture metrics (after refactor v2, dev a5d01e3)

Regenerate: `uv run python scripts/arch_stats.py --label LABEL > docs/refactor/FILE.md`

## 1. Size

| package | modules | source lines | test lines |
| --- | --- | --- | --- |
| contract | 4 | 543 | 286 |
| gateway | 29 | 1576 | 3170 |
| tracker | 27 | 1447 | 1633 |

Vendored Google code (`findhub_gateway._vendor`, collapsed): 33357 non-blank lines.

### contract

| module | lines | functions | classes |
| --- | --- | --- | --- |
| `__init__` | 71 | 0 | 0 |
| `client` | 205 | 13 | 1 |
| `errors` | 51 | 2 | 2 |
| `models` | 216 | 3 | 16 |

### gateway

| module | lines | functions | classes |
| --- | --- | --- | --- |
| `__init__` | 7 | 0 | 0 |
| `api` | 4 | 0 | 0 |
| `api.app` | 21 | 2 | 0 |
| `api.problems` | 41 | 5 | 0 |
| `api.routes` | 32 | 4 | 0 |
| `api.security` | 16 | 1 | 0 |
| `app` | 1 | 0 | 0 |
| `app.auth_cli` | 91 | 7 | 0 |
| `app.server` | 28 | 3 | 0 |
| `app.settings` | 26 | 0 | 1 |
| `app.wiring` | 61 | 5 | 0 |
| `clock` | 5 | 1 | 0 |
| `demo` | 56 | 10 | 2 |
| `errors` | 26 | 2 | 1 |
| `google` | 18 | 0 | 0 |
| `google.backend` | 115 | 10 | 1 |
| `google.bootstrap` | 70 | 2 | 0 |
| `google.error_map` | 91 | 8 | 1 |
| `google.fcm` | 152 | 17 | 3 |
| `google.login` | 167 | 10 | 0 |
| `google.mapping` | 74 | 6 | 0 |
| `google.session` | 74 | 8 | 1 |
| `services` | 19 | 0 | 0 |
| `services.devices` | 62 | 4 | 1 |
| `services.health` | 12 | 1 | 0 |
| `services.locate` | 97 | 7 | 1 |
| `services.ports` | 37 | 11 | 4 |
| `services.runtime` | 45 | 1 | 1 |
| `services.watchdog` | 128 | 8 | 2 |

### tracker

| module | lines | functions | classes |
| --- | --- | --- | --- |
| `__init__` | 3 | 0 | 0 |
| `adapters` | 7 | 0 | 0 |
| `adapters.heartbeat` | 22 | 2 | 1 |
| `adapters.log_notifier` | 10 | 1 | 1 |
| `app` | 1 | 0 | 0 |
| `app.cli` | 80 | 6 | 0 |
| `app.commands` | 157 | 13 | 1 |
| `app.settings` | 28 | 0 | 1 |
| `app.wiring` | 68 | 4 | 0 |
| `domain` | 45 | 0 | 0 |
| `domain.events` | 55 | 0 | 7 |
| `domain.geo` | 18 | 1 | 0 |
| `domain.health` | 185 | 9 | 2 |
| `domain.models` | 87 | 5 | 3 |
| `domain.movement` | 43 | 1 | 0 |
| `domain.notifications` | 69 | 1 | 1 |
| `errors` | 9 | 0 | 4 |
| `persistence` | 19 | 0 | 0 |
| `persistence.database` | 73 | 7 | 0 |
| `persistence.queries` | 72 | 7 | 0 |
| `services` | 16 | 0 | 0 |
| `services.clock` | 5 | 1 | 0 |
| `services.cycle_report` | 67 | 4 | 2 |
| `services.poll_cycle` | 189 | 11 | 2 |
| `services.ports` | 16 | 1 | 1 |
| `services.retention` | 29 | 1 | 1 |
| `services.scheduler` | 74 | 4 | 1 |

## 2. Internal imports

### contract

| module | imports (same package) | imports (other workspace) |
| --- | --- | --- |
| `__init__` | `client`, `errors`, `models` | - |
| `client` | `errors`, `models` | - |
| `errors` | - | - |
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
```

### gateway

| module | imports (same package) | imports (other workspace) |
| --- | --- | --- |
| `__init__` | - | - |
| `api` | `api.app`, `api.problems` | - |
| `api.app` | `__init__`, `api.problems`, `api.routes`, `services` | - |
| `api.problems` | `errors` | `findhub_contract` |
| `api.routes` | `__init__`, `api.security`, `services` | `findhub_contract` |
| `api.security` | `errors` | `findhub_contract` |
| `app` | - | - |
| `app.auth_cli` | `errors`, `google` | `findhub_contract` |
| `app.server` | `api`, `app.settings`, `app.wiring` | - |
| `app.settings` | - | - |
| `app.wiring` | `app.settings`, `clock`, `demo`, `google`, `services` | - |
| `clock` | - | - |
| `demo` | `services` | `findhub_contract` |
| `errors` | - | `findhub_contract` |
| `google` | `google.backend`, `google.fcm`, `google.login`, `google.session` | - |
| `google.backend` | `errors`, `google.bootstrap`, `google.error_map`, `google.fcm`, `google.mapping`, `google.session`, `services` | `findhub_contract` |
| `google.bootstrap` | - | - |
| `google.error_map` | `errors`, `google.bootstrap` | `findhub_contract` |
| `google.fcm` | `google.bootstrap`, `google.session`, `services` | - |
| `google.login` | `errors`, `google.backend`, `google.bootstrap`, `google.error_map`, `google.fcm`, `google.session` | `findhub_contract` |
| `google.mapping` | - | `findhub_contract` |
| `google.session` | `google.bootstrap` | `findhub_contract` |
| `services` | `services.devices`, `services.health`, `services.locate`, `services.ports`, `services.runtime`, `services.watchdog` | - |
| `services.devices` | `errors`, `services.ports` | `findhub_contract` |
| `services.health` | `services.watchdog` | `findhub_contract` |
| `services.locate` | `clock`, `errors`, `services.devices`, `services.ports` | `findhub_contract` |
| `services.ports` | - | `findhub_contract` |
| `services.runtime` | `services.devices`, `services.locate`, `services.ports`, `services.watchdog` | - |
| `services.watchdog` | `clock`, `services.ports` | `findhub_contract` |

Import cycles: none

```mermaid
flowchart LR
    n___init__["__init__"]
    n_api["api"]
    n_api_app["api.app"]
    n_api_problems["api.problems"]
    n_api_routes["api.routes"]
    n_api_security["api.security"]
    n_app["app"]
    n_app_auth_cli["app.auth_cli"]
    n_app_server["app.server"]
    n_app_settings["app.settings"]
    n_app_wiring["app.wiring"]
    n_clock["clock"]
    n_demo["demo"]
    n_errors["errors"]
    n_google["google"]
    n_google_backend["google.backend"]
    n_google_bootstrap["google.bootstrap"]
    n_google_error_map["google.error_map"]
    n_google_fcm["google.fcm"]
    n_google_login["google.login"]
    n_google_mapping["google.mapping"]
    n_google_session["google.session"]
    n_services["services"]
    n_services_devices["services.devices"]
    n_services_health["services.health"]
    n_services_locate["services.locate"]
    n_services_ports["services.ports"]
    n_services_runtime["services.runtime"]
    n_services_watchdog["services.watchdog"]
    n_api --> n_api_app
    n_api --> n_api_problems
    n_api_app --> n___init__
    n_api_app --> n_api_problems
    n_api_app --> n_api_routes
    n_api_app --> n_services
    n_api_problems --> n_errors
    n_api_routes --> n___init__
    n_api_routes --> n_api_security
    n_api_routes --> n_services
    n_api_security --> n_errors
    n_app_auth_cli --> n_errors
    n_app_auth_cli --> n_google
    n_app_server --> n_api
    n_app_server --> n_app_settings
    n_app_server --> n_app_wiring
    n_app_wiring --> n_app_settings
    n_app_wiring --> n_clock
    n_app_wiring --> n_demo
    n_app_wiring --> n_google
    n_app_wiring --> n_services
    n_demo --> n_services
    n_google --> n_google_backend
    n_google --> n_google_fcm
    n_google --> n_google_login
    n_google --> n_google_session
    n_google_backend --> n_errors
    n_google_backend --> n_google_bootstrap
    n_google_backend --> n_google_error_map
    n_google_backend --> n_google_fcm
    n_google_backend --> n_google_mapping
    n_google_backend --> n_google_session
    n_google_backend --> n_services
    n_google_error_map --> n_errors
    n_google_error_map --> n_google_bootstrap
    n_google_fcm --> n_google_bootstrap
    n_google_fcm --> n_google_session
    n_google_fcm --> n_services
    n_google_login --> n_errors
    n_google_login --> n_google_backend
    n_google_login --> n_google_bootstrap
    n_google_login --> n_google_error_map
    n_google_login --> n_google_fcm
    n_google_login --> n_google_session
    n_google_session --> n_google_bootstrap
    n_services --> n_services_devices
    n_services --> n_services_health
    n_services --> n_services_locate
    n_services --> n_services_ports
    n_services --> n_services_runtime
    n_services --> n_services_watchdog
    n_services_devices --> n_errors
    n_services_devices --> n_services_ports
    n_services_health --> n_services_watchdog
    n_services_locate --> n_clock
    n_services_locate --> n_errors
    n_services_locate --> n_services_devices
    n_services_locate --> n_services_ports
    n_services_runtime --> n_services_devices
    n_services_runtime --> n_services_locate
    n_services_runtime --> n_services_ports
    n_services_runtime --> n_services_watchdog
    n_services_watchdog --> n_clock
    n_services_watchdog --> n_services_ports
```

### tracker

| module | imports (same package) | imports (other workspace) |
| --- | --- | --- |
| `__init__` | - | - |
| `adapters` | `adapters.heartbeat`, `adapters.log_notifier` | - |
| `adapters.heartbeat` | - | - |
| `adapters.log_notifier` | `domain` | - |
| `app` | - | - |
| `app.cli` | `app`, `app.commands`, `app.settings`, `app.wiring`, `errors`, `persistence` | - |
| `app.commands` | `domain`, `persistence`, `persistence.queries`, `services` | `findhub_contract` |
| `app.settings` | - | `findhub_contract` |
| `app.wiring` | `adapters`, `app.settings`, `domain`, `persistence`, `services` | `findhub_contract` |
| `domain` | `domain.events`, `domain.health`, `domain.models`, `domain.movement`, `domain.notifications` | - |
| `domain.events` | `domain.models` | - |
| `domain.geo` | - | - |
| `domain.health` | `domain.events` | `findhub_contract` |
| `domain.models` | - | `findhub_contract` |
| `domain.movement` | `domain.events`, `domain.geo`, `domain.models` | - |
| `domain.notifications` | `domain.events` | - |
| `errors` | - | - |
| `persistence` | `persistence.database`, `persistence.queries` | - |
| `persistence.database` | `domain`, `errors` | - |
| `persistence.queries` | `domain` | - |
| `services` | `services.clock`, `services.cycle_report`, `services.poll_cycle`, `services.ports`, `services.retention`, `services.scheduler` | - |
| `services.clock` | - | - |
| `services.cycle_report` | `domain` | `findhub_contract` |
| `services.poll_cycle` | `adapters`, `domain`, `errors`, `persistence`, `persistence.queries`, `services.clock`, `services.cycle_report`, `services.ports`, `services.retention` | `findhub_contract` |
| `services.ports` | `domain` | - |
| `services.retention` | `persistence`, `persistence.queries` | - |
| `services.scheduler` | `adapters`, `domain`, `services.poll_cycle` | `findhub_contract` |

Import cycles: none

```mermaid
flowchart LR
    n___init__["__init__"]
    n_adapters["adapters"]
    n_adapters_heartbeat["adapters.heartbeat"]
    n_adapters_log_notifier["adapters.log_notifier"]
    n_app["app"]
    n_app_cli["app.cli"]
    n_app_commands["app.commands"]
    n_app_settings["app.settings"]
    n_app_wiring["app.wiring"]
    n_domain["domain"]
    n_domain_events["domain.events"]
    n_domain_geo["domain.geo"]
    n_domain_health["domain.health"]
    n_domain_models["domain.models"]
    n_domain_movement["domain.movement"]
    n_domain_notifications["domain.notifications"]
    n_errors["errors"]
    n_persistence["persistence"]
    n_persistence_database["persistence.database"]
    n_persistence_queries["persistence.queries"]
    n_services["services"]
    n_services_clock["services.clock"]
    n_services_cycle_report["services.cycle_report"]
    n_services_poll_cycle["services.poll_cycle"]
    n_services_ports["services.ports"]
    n_services_retention["services.retention"]
    n_services_scheduler["services.scheduler"]
    n_adapters --> n_adapters_heartbeat
    n_adapters --> n_adapters_log_notifier
    n_adapters_log_notifier --> n_domain
    n_app_cli --> n_app
    n_app_cli --> n_app_commands
    n_app_cli --> n_app_settings
    n_app_cli --> n_app_wiring
    n_app_cli --> n_errors
    n_app_cli --> n_persistence
    n_app_commands --> n_domain
    n_app_commands --> n_persistence
    n_app_commands --> n_persistence_queries
    n_app_commands --> n_services
    n_app_wiring --> n_adapters
    n_app_wiring --> n_app_settings
    n_app_wiring --> n_domain
    n_app_wiring --> n_persistence
    n_app_wiring --> n_services
    n_domain --> n_domain_events
    n_domain --> n_domain_health
    n_domain --> n_domain_models
    n_domain --> n_domain_movement
    n_domain --> n_domain_notifications
    n_domain_events --> n_domain_models
    n_domain_health --> n_domain_events
    n_domain_movement --> n_domain_events
    n_domain_movement --> n_domain_geo
    n_domain_movement --> n_domain_models
    n_domain_notifications --> n_domain_events
    n_persistence --> n_persistence_database
    n_persistence --> n_persistence_queries
    n_persistence_database --> n_domain
    n_persistence_database --> n_errors
    n_persistence_queries --> n_domain
    n_services --> n_services_clock
    n_services --> n_services_cycle_report
    n_services --> n_services_poll_cycle
    n_services --> n_services_ports
    n_services --> n_services_retention
    n_services --> n_services_scheduler
    n_services_cycle_report --> n_domain
    n_services_poll_cycle --> n_adapters
    n_services_poll_cycle --> n_domain
    n_services_poll_cycle --> n_errors
    n_services_poll_cycle --> n_persistence
    n_services_poll_cycle --> n_persistence_queries
    n_services_poll_cycle --> n_services_clock
    n_services_poll_cycle --> n_services_cycle_report
    n_services_poll_cycle --> n_services_ports
    n_services_poll_cycle --> n_services_retention
    n_services_ports --> n_domain
    n_services_retention --> n_persistence
    n_services_retention --> n_persistence_queries
    n_services_scheduler --> n_adapters
    n_services_scheduler --> n_domain
    n_services_scheduler --> n_services_poll_cycle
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
| `api` | - |
| `api.app` | `fastapi` |
| `api.problems` | `fastapi` |
| `api.routes` | `fastapi` |
| `api.security` | `fastapi` |
| `app` | - |
| `app.auth_cli` | - |
| `app.server` | `uvicorn` |
| `app.settings` | `pydantic`, `pydantic_settings` |
| `app.wiring` | - |
| `clock` | - |
| `demo` | - |
| `errors` | - |
| `google` | - |
| `google.backend` | - |
| `google.bootstrap` | - |
| `google.error_map` | `aiohttp` |
| `google.fcm` | - |
| `google.login` | - |
| `google.mapping` | - |
| `google.session` | `aiohttp` |
| `services` | - |
| `services.devices` | - |
| `services.health` | - |
| `services.locate` | - |
| `services.ports` | - |
| `services.runtime` | - |
| `services.watchdog` | - |

### tracker

| module | third-party (top-level import name) |
| --- | --- |
| `__init__` | - |
| `adapters` | - |
| `adapters.heartbeat` | `httpx` |
| `adapters.log_notifier` | - |
| `app` | - |
| `app.cli` | - |
| `app.commands` | - |
| `app.settings` | `pydantic`, `pydantic_settings` |
| `app.wiring` | `httpx` |
| `domain` | - |
| `domain.events` | - |
| `domain.geo` | - |
| `domain.health` | - |
| `domain.models` | `sqlalchemy`, `sqlmodel` |
| `domain.movement` | - |
| `domain.notifications` | - |
| `errors` | - |
| `persistence` | - |
| `persistence.database` | `sqlalchemy`, `sqlmodel` |
| `persistence.queries` | `sqlalchemy`, `sqlmodel` |
| `services` | - |
| `services.clock` | - |
| `services.cycle_report` | - |
| `services.poll_cycle` | `sqlalchemy`, `sqlmodel` |
| `services.ports` | - |
| `services.retention` | `sqlalchemy` |
| `services.scheduler` | - |

## 4. Complexity

### Top 20 by cyclomatic complexity

| location | function | complexity | lines | params |
| --- | --- | --- | --- | --- |
| `packages/gateway/src/findhub_gateway/services/watchdog.py:82` | `check_once` | 14 | 34 | 0 |
| `packages/tracker/src/findhub_tracker/domain/movement.py:10` | `detect_movement` | 13 | 40 | 5 |
| `packages/gateway/src/findhub_gateway/google/backend.py:85` | `locate` | 9 | 32 | 2 |
| `packages/tracker/src/findhub_tracker/app/commands.py:110` | `_resolve` | 9 | 11 | 2 |
| `packages/tracker/src/findhub_tracker/domain/health.py:123` | `on_cycle_health` | 9 | 44 | 3 |
| `packages/tracker/src/findhub_tracker/services/scheduler.py:67` | `_probe_until` | 9 | 22 | 2 |
| `packages/gateway/src/findhub_gateway/google/bootstrap.py:30` | `load_fork` | 8 | 44 | 2 |
| `packages/gateway/src/findhub_gateway/services/devices.py:36` | `list` | 8 | 27 | 1 |
| `packages/tracker/src/findhub_tracker/domain/notifications.py:29` | `notification_for` | 8 | 48 | 1 |
| `packages/gateway/src/findhub_gateway/google/error_map.py:101` | `map_exception` | 7 | 18 | 1 |
| `packages/gateway/src/findhub_gateway/app/auth_cli.py:81` | `run` | 6 | 29 | 1 |
| `packages/gateway/src/findhub_gateway/google/mapping.py:45` | `device_from_row` | 6 | 23 | 2 |
| `packages/gateway/src/findhub_gateway/google/mapping.py:70` | `report_from_row` | 6 | 21 | 1 |
| `packages/gateway/src/findhub_gateway/google/session.py:30` | `read_auth_state` | 6 | 24 | 1 |
| `packages/tracker/src/findhub_tracker/app/commands.py:170` | `export` | 6 | 22 | 2 |
| `packages/tracker/src/findhub_tracker/app/commands.py:79` | `status` | 6 | 22 | 2 |
| `packages/tracker/src/findhub_tracker/domain/health.py:168` | `_unhealthy` | 6 | 8 | 3 |
| `packages/tracker/src/findhub_tracker/services/poll_cycle.py:113` | `_poll_devices` | 6 | 17 | 2 |
| `packages/gateway/src/findhub_gateway/api/security.py:12` | `require_token` | 5 | 10 | 2 |
| `packages/gateway/src/findhub_gateway/google/fcm.py:110` | `stop` | 5 | 19 | 0 |

### Functions over 50 lines

none

### Functions with more than 5 parameters (excluding self/cls)

none
