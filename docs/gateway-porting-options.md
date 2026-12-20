# Gateway Google layer: porting options

Compares two ways to build the gateway's Google layer: trimming upstream
GoogleFindMyTools (Option 1) or vendoring the GoogleFindMy-HA fork (Option 2).
Based on the local clones (upstream `leonboe1/GoogleFindMyTools` at `660be53`,
2026-10-23; fork `BSkando/GoogleFindMy-HA` at `01ee818`, the `chore(release): 1.11.0`
commit of 2026-12-16; the tag `1.11.0` itself is its parent `08bfee6`, which we vendor,
and differs only in the version strings, e.g. `const.py` `INTEGRATION_VERSION = "1.15.50"`),
their full git history, and upstream's GitHub issue and PR lists as of 2026-12-19.
Paths below are relative to the fork's `custom_components/googlefindmy/` unless
they say otherwise. "SLOC" means lines without comments and docstrings. Figures
marked *est.* are estimates; all other figures were measured.

## Verdict

**Choose Option 2, in a specific form: copy the fork's protocol files unchanged,
choose which files to include but never edit inside them, and add a small adapter of our own
(Option 2b below).** Upstream is broken today and nobody is fixing it. Since about
2026-12-01, Google returns no crowdsourced reports to its locate request
(upstream issue #127; the fix, PR #128, is still unmerged), and the maintainer has
not answered issues for months. The fork fixed the same break on 2026-12-07
(`031a1fdf`) and ships a fix every few days. The fork can already run its protocol
layer without Home Assistant: its own `main.py` CLI fakes the `homeassistant.*`
modules, keeps tokens in a JSON file, and runs list and locate end to end. So the
work for Option 2 is an adapter of roughly 300–500 lines (*est.*), not a port. The
user is right that trimming the fork file by file is as much picking and choosing
as Option 1, and with the fork's churn (+12.9k/−1.5k lines in the protocol folders
in 5 months) it would be worse. Keeping the copied files identical to the fork
avoids that: an update becomes "move the pin, copy again, run our tests".

## Comparison

| | Option 1: trim upstream and port fixes | Option 2a: copy fork, then trim and edit it | **Option 2b: copy fork unchanged plus adapter** |
|---|---|---|---|
| Effort to a first working gateway | 2–3 weeks (*est.*): make ~2.0k SLOC async, write the FCM receiver, port at least 5 fixes, regenerate the protobuf code | 1–1.5 weeks (*est.*): edit 6 HA touch points across 61 files, replace the 5.2k-line FCM receiver | **3–5 days (*est.*)**: copy the files the way `main.py` uses them, plus our adapter and contract tests |
| Code we own | ~3.1k raw / 2.0k SLOC, all of it edited by us | ~26k raw / 14.5k SLOC, edited by us | ~300–500 lines of adapter (*est.*); 26k lines copied unchanged |
| Robustness out of the box | Low. Missing: requester-type fix, FCM base64 padding, rotated identity keys, owner-key versions, push-token health, IPv4 fallback, locate timeouts | High (the fork's code) | High (the fork's code) |
| Cost of future updates | Each fix found and ported by hand. Upstream itself delivers next to nothing (5 protocol commits since 2025-03) | Each fork release is a 3-way merge into large edited files (`decrypt_locations.py` 3.0k lines, 50 commits in 6 months) | Move the pin and copy again; only our adapter can break |
| Main risks | We have to notice Google-side breaks ourselves; we rebuild the fork's decrypt and FCM work | Merge conflicts; the copy drifts away from the fork | Depends on the fork's private seams (`_register_instance`, `FcmReceiverHA`, the coordinator stub); the fake HA modules can hide a missing symbol; the fork could drop the standalone CLI; the fork has introduced bugs before (see the fix inventory) |

## Option 2: what the fork code needs

### Which files are needed (traced by import analysis, not by running the code)

Starting points: `NovaApi/ListDevices/nbe_list_devices.py`,
`NovaApi/ExecuteAction/LocateTracker/{location_request,decrypt_locations}.py`,
`NovaApi/ExecuteAction/LocatePhone/phone_locate.py` (phone battery),
`SpotApi/GetEidInfoForE2eeDevices/get_owner_key.py`,
`Auth/{token_cache,token_refresh,adm_token_retrieval,aas_token_retrieval,spot_token_retrieval}.py`
and `Auth/firebase_messaging/`. Excluded: `api.py`, `coordinator/`, the
`fmdn_finder/` BLE code, `PlaySound`, `CreateBleDevice/create_ble_device`,
`UploadPrecomputedPublicKeyIds`, and the browser flows.

- **Gateway runtime: 78 files, 31.7k raw lines** (including ~600 lines of generated
  `_pb2` code). Without `Auth/fcm_receiver_ha.py` (5,174 lines): **61 Python files,
  26.0k raw / 14.5k SLOC**.
- Largest files: `decrypt_locations.py` (3,018), `decoder.py` (2,381),
  `nova_request.py` (2,035), `const.py` (1,735), `fcmpushclient.py` (1,464),
  `fcmregister.py` (1,340), `location_request.py` (1,300).
- Integration-level modules pulled in: `const` (constants only, no HA import),
  `exceptions`, `_reauth_reason`, `entry_self_write`, `location_row_markers`,
  `proto3_defaults`, `sound_pair`, `typing_utils`, `unknown_field_tree`,
  `example_data_provider`. Together they total 2.6k lines, and only `exceptions.py`
  imports Home Assistant.
- The package's own `__init__.py` (11.5k lines of HA setup code) is never loaded
  in standalone mode. `main.py` registers a lazy stand-in for
  `custom_components.googlefindmy` that only provides `get_proto_decoder`.
- **Host-side auth CLI**: 5 more files, 5.5k raw / 3.0k SLOC: `main.py` (2,574),
  `chrome_driver.py` (1,624), `Auth/auth_flow.py` (672),
  `KeyBackup/shared_key_retrieval.py` (561), `browser_deps.py` (86). All Selenium
  imports are lazy or under `TYPE_CHECKING`, so the gateway's files never import
  Selenium.

### Home Assistant touch points in those files

| Where | What it uses | What it is for | Replacement |
|---|---|---|---|
| `Auth/token_cache.py:34-35` | `HomeAssistant`, `helpers.storage.Store` | Token cache kept per config entry | Already written: `main.py:_register_file_cache` (lines 302–530) has `_FileCache`, a JSON file with atomic writes, mode 0600, deferred writes and soft invalidation. Reuse it, or copy it into the adapter |
| `exceptions.py:11` | `HomeAssistantError` as base class | `MissingTokenCacheError`, `FatalRegistrationError` | A fake `homeassistant.exceptions` that makes plain `Exception` subclasses (`main.py:183`) |
| `SpotApi/.../get_owner_key.py:43` | `ConfigEntryAuthFailed` | Signals that re-authentication is needed | Same fake module; the adapter maps the exception to `auth.state=revoked` |
| `Auth/token_refresh.py:34`, `NovaApi/nova_request.py:88` | `HomeAssistant` | Type hints only (`TYPE_CHECKING`) | Nothing to do |
| `NovaApi/nova_request.py:1625` | `aiohttp_client.async_get_clientsession(hass)` | Shared HTTP session, only when HA has been registered | Pass `session=` on every call (the CLI does this) |
| `Auth/fcm_receiver_ha.py:85-86,124` | `issue_registry`, `async_get_clientsession`, `HomeAssistant` | Repair notices and the HTTP session | Faked in the CLI. HA calls only run when `hass` is set |
| `Auth/fcm_receiver_ha.py` | `coordinator` (writes the payload, `push_updated`, …) | Delivers pushes to HA entities | `main.py:_setup_fcm_receiver` passes a `SimpleNamespace` stand-in for the coordinator with the 8 attributes the receiver needs |
| `location_request.py:264-325` | `FcmReceiverProtocol` plus `register_fcm_receiver_provider` | The point where the receiver plugs in | Register `FcmReceiverHA` (as the CLI does), or later our own class with the protocol's 2 methods |

Runtime assumptions:
- No `hass` event loop. Everything is plain asyncio, and the CLI uses `asyncio.run`.
- No config entries. The entry ID is `""`, the documented single-account mode.
- Without a shared aiohttp session, `nova_request` creates one per call and logs a
  warning, so the adapter must pass its own session.
- Locate waits are bounded: `asyncio.wait_for(..., LOCATION_REQUEST_TIMEOUT_S=30)`
  (`location_request.py:1114`, `const.py:1227`). A locate the server did not
  accept raises `LocationRequestNotAcceptedError`.

### Running without Home Assistant is already supported

`main.py:60-245` detects a copy that is not at `custom_components/googlefindmy`. It
then registers a virtual `custom_components.googlefindmy` package that points at
the copy, and installs an import hook that fakes every `homeassistant.*` module.
After that, `main.py` signs in (Chrome), fetches the AAS token, the shared and
owner keys and the FCM credentials, writes `secrets.json`
(`GOOGLEFINDMY_SECRETS_PATH` sets the path), lists devices and locates them
(`nbe_list_devices._async_cli_main`). The fork maintains this path actively: 51
commits to `main.py` in 6 months, guarded by `tests/test_main*.py`. It also ships
`docker-login/`, which runs Chrome and noVNC in a container. For our host-side
`findhub-auth`, the fork's CLI essentially already exists.

### Tests

`tests/` holds 329k lines in about 590 entries. 258 test files import protocol
modules, and 154 of them (63k lines) never mention `hass`. Examples:
`test_decrypt_locations*.py`, `test_rotated_identity_keys.py`,
`test_fcm_register.py`, `test_fcmpushclient_*.py`, `test_adm_token_retrieval.py`,
`test_get_owner_key.py`, `test_decoder_*.py`, `test_main*.py`. The shared
`conftest.py`, however, needs the `pytest-homeassistant` plugin. Two ways to use
them:
1. Run the fork's own suite against our pin in a dev-only CI job, with HA
   installed. That job lives in the fork's repository layout, not ours.
2. Copy about 10 relevant files and fix their imports (*est.* 1–2 days).

## Option 1: fixes we would have to port

Upstream's protocol code has had 5 commits since 2025-03. The last code change
was the FCM `X-Android-Cert` header (PR #93, 2026-05-05). Upstream issues show
the maintainer has not responded for months, with open fix PRs #114, #122, #126
and #128 unmerged. The fork has 5,874 commits since 2025-09, of which 367 touch
`NovaApi` and 417 touch `Auth`, at 30–80 protocol commits per month.

### Upstream is broken or outdated today

| # | Problem in upstream | Fork fix | Size | Separable from the fork's async rewrite? |
|---|---|---|---|---|
| 1 | **Since ~2026-12-01 Google returns no crowdsourced reports** to a `SPOT_DEVICE` requester (#127) | `031a1fdf` 2026-12-07: set `requestMetadata.type = ANDROID_DEVICE` (`location_request.py:418-423`) | 10 lines | Yes, a local patch |
| 2 | FCM payload `Incorrect padding` crash (#124); `crypto-key` and `salt` are cut out by position | `2634f71f`, `da409ebf` (2026-02): restore base64 padding; parse the headers by name | ~20–40 lines in `fcmpushclient.py` | Yes |
| 3 | Locate waits in a busy loop forever; `exit(1)` on a decrypt error | `asyncio.wait_for` with a 30 s timeout, typed exceptions | Rewrite | No, part of the async rewrite |
| 4 | Owner key held in one version only; a version mismatch ends in `exit(1)` (#67, #97, #107) | Owner-key versions, vault listing, version fallback (2026-02 to 2026-11; `get_owner_key.py`, `vault_web_api.py`) | ~1.2k lines | No, depends on the fork's token cache |
| 5 | Trackers whose identity key Google rotated cannot be decrypted (field 29 `keyRotationInformation`, seen on 2 trackers 2026-12-12) | `64f70df9` and 6 follow-ups | 228 lines in `decrypt_locations.py` plus tests | No, relies on the fork's candidate-key machinery |
| 6 | Protobuf gencode 4.25; `.proto` files lack 30-plus fields (`domainKeyVersion`, `semanticLocationIdentifier`, `PhoneInformation`, `KeyRotationInformation`, `DeviceEncryptionScheme`, …) | `.proto` files 299 → 773 lines, regenerated for protobuf 6 | Copy the `.proto` files and regenerate | Yes |
| 7 | Push token that Google accepts but never delivers to | `23e5e7b9` 2026-11-14: detect the dead token, then re-register | ~170 lines plus `const` | No, lives in `fcm_receiver_ha.py` |
| 8 | MCS connection hangs on hosts with a broken IPv6 route | `615decbe`: Happy Eyeballs connect with a 12 s cap per attempt | ~150 lines in `fcmpushclient.py` | Mostly yes |

### Nice to have, or not about bugs

- Phone location and battery through phone action 4: `LocatePhone/` with 7
  files and ~1.2k lines; AES-CBC decryption with a per-request key. Seen on
  only 1 phone (n=1).
- P-256 (32-byte EID) crowdsourced decryption: the decryption method is
  still unconfirmed (`docs/CRYPTOGRAPHY.md`, "Open item").
- FCM fixes: poison-message handling, a stop/teardown race, cleanup of orphaned
  web-push subscriptions, a supervisor restart, credentials-updated handling.
- Token handling: preserving the AAS token when a scoped token is invalidated,
  ADM token TTL tracking, cooldowns after a 401 (`adm_token_retrieval.py`,
  `token_refresh.py`, `nova_request.py`). Upstream fetches a new ADM token on
  every call, which works but adds an extra round trip each time.
- Not upstream bugs: the fork's "Issue #155" crypto fixes (`calculate_r`,
  `is_mcu_tracker`, `ef080806`) repaired bugs the fork itself had introduced.
  Upstream's `calculate_r` reduces `mod order` correctly. This also shows the
  fork can ship regressions.

Port size for Option 1 at a comparable level of robustness: items 1–8 add ~2k
lines (*est.*) on top of a rewrite of upstream's ~2.0k SLOC. Items 4, 5 and 7
cannot be lifted out cleanly.

## Maintenance

- **Upstream as the source:** nothing much arrives from upstream, so every fix
  would have to be picked out of the fork's history by hand (e.g. with
  `git log -i --grep '^fix' -- NovaApi Auth ...`). Of the fork's commits in those
  folders, 165 in `NovaApi` and 198 in `Auth` are `fix` commits. Most concern HA
  behaviour, so sorting them is the recurring cost.
- **Fork, trimmed and edited (2a):** files we would edit change often. In the last
  6 months `decrypt_locations.py` had 50 commits, `location_request.py` 32,
  `fcm_receiver_ha.py` 56, `decoder.py` 39 and `const.py` 137. From v1.7.14 to
  1.11.0 the protocol folders changed by +12.9k/−1.5k lines in 53 files. Merging
  that into edited copies would conflict constantly.
- **Fork, copied unchanged (2b):** a script copies a fixed file list from a pinned
  fork tag and fails if the import closure gains a module we do not cover.
  `UPSTREAM.md` records the tag. Only the adapter can conflict, and it touches the
  same seams `main.py` does, so a diff of `main.py` between two tags shows what
  the adapter must follow. Keep the option to switch to 2a at a pin if the fork
  ever drops standalone mode.

## Licensing and dependencies

- Both projects are GPL-3.0, and the gateway is GPL either way. The fork's
  `Auth/firebase_messaging/` comes from sdb9696/firebase-messaging (MIT).
- Gateway runtime (Option 2b, measured from imports): `aiohttp`,
  `cryptography`, `ecdsa`, `pycryptodomex`, `protobuf>=6.31` (optionally
  `googleapis-common-protos`), `grpclib`, `http-ece`, `pyscrypt`, `gpsoauth`
  (loaded dynamically). No Selenium, `requests`, `httpx`, `bs4` or `frida`.
  Upstream needs `requests`, `httpx` with `h2`, `bs4`, `aiohttp`, and also lists
  Selenium, `undetected-chromedriver`, `frida` and `pytz`. Selenium sits in
  upstream's runtime import chain.
- Auth extra (host only): `selenium>=4.25` and `undetected-chromedriver>=3.5.5`
  plus a local Chrome.
- Python: the fork develops on 3.14 (`pyproject.toml`), and HA's minimum is 3.13.
  All closure files parse on 3.12. **Decision: the project targets 3.15.** All
  85 protocol files compile on 3.15.1, and every planned runtime dependency
  installs and imports on it. The fork is not tested on 3.15, so the vendoring
  phase's import smoke test is the real check.
- `ecdsa` carries CVE-2024-23342 (a timing attack on signing; upstream issue #129).
  We only verify and decrypt, so the risk is low; note it.

## Porting plan (Option 2b)

1. **Pin and copy.** Write `packages/gateway/scripts/sync_fork.py`: given a fork
   tag, copy `Auth/`, `NovaApi/`, `SpotApi/`, `FMDNCrypto/`, `KeyBackup/`,
   `ProtoDecoders/`, the 10 helper modules listed above, and `main.py`,
   `chrome_driver.py`, `browser_deps.py` for the auth extra. Target:
   `src/findhub_gateway/_vendor/gfmy/`. The folder name must not be
   `custom_components/googlefindmy`, so that standalone mode switches on. Drop
   `PlaySound/`, `CreateBleDevice/create_ble_device.py`,
   `UploadPrecomputedPublicKeyIds/` and `fmdn_finder/` at file level. Record the
   tag and file list in `UPSTREAM.md`. Make the script fail on any new import
   outside the list (reuse the AST import walker).
2. **Bootstrap.** Write `google/bootstrap.py`, about 150 lines: register the virtual
   package and the fake `homeassistant` modules, as in `main.py:60-245`. Either
   import those lines or copy them, with a test that our copy matches the pinned
   `main.py` block. Set `GOOGLEFINDMY_SECRETS_PATH` from our `SecretsStore`.
3. **Cache and session.** Register `_FileCache` (from `main.py`) for entry `""`
   and keep one `aiohttp.ClientSession` for the life of the process; pass it to
   every call.
4. **Push.** Start `FcmReceiverHA` with the stand-in coordinator, as
   `main.py:_setup_fcm_receiver` does. Our watchdog reads its state for
   `/v1/health` `push.*`. Later, optionally, replace it with our own
   `FcmReceiverProtocol` implementation (2 methods) on top of `fcmpushclient`. Do
   that only if the 5.2k-line receiver causes trouble.
5. **Adapter for the contract.** `devices()` calls `async_request_device_list`,
   then the decoder, and maps to `Device` (type from `SpotDeviceType`, plus
   manufacturer, model, image). `locate(id, timeout)` calls
   `get_location_data_for_device` and maps to `LocationReport`, with phone
   battery from `LocatePhone` when present. Coalescing and the concurrency cap
   stay in our code. Map exceptions: `LocationRequestNotAcceptedError` →
   `upstream_error`, `ConfigEntryAuthFailed`/`MissingTokenCacheError` → `revoked`
   or `incomplete`, a timeout → `locate_timeout`.
6. **Auth CLI.** `findhub-auth` with the `[auth]` extra runs the copied `main.py`
   flow on the host and writes `data/secrets/secrets.json`. `docker-login/` stays
   an optional path for headless hosts.
7. **Tests.** Contract tests use recorded protobuf fixtures, which can be
   borrowed from the fork's `tests/fixtures`. Also add a smoke test that imports
   the copied closure with no `homeassistant` package installed. As an optional
   dev-only CI job, run the fork's own `test_main*.py`, decrypt and FCM tests at
   the pinned tag.
8. **Update routine.** Check fork releases monthly, or right away when a locate
   breaks. Run `sync_fork.py <tag>`, then the tests, then review the `main.py`
   diff for changes to the seams we use.
