# Find Hub gateway — API contract (v1)

The gateway is the only component that talks to Google Find Hub. It wraps the
protocol code of GoogleFindMy-HA (GPL-3.0, derived from GoogleFindMyTools),
copied unchanged from a pinned release, and answers questions; it does not
schedule, store history or notify. The tracker calls it over HTTP.

## Conventions

| Topic | Rule |
|---|---|
| Base URL | `http://gateway:8080/v1` on the internal compose network. The port is not published to the host. |
| Auth | None by default (internal network). Optional shared secret: if `GATEWAY_TOKEN` is set, every request except `GET /v1/health` needs `Authorization: Bearer <token>`. |
| Format | JSON, UTF-8. Field names in `snake_case`. |
| Time | ISO 8601 in UTC with `Z`, e.g. `2026-12-19T14:03:22Z`. |
| Coordinates | WGS 84 decimal degrees (floats). Distances in metres. |
| Errors | `application/problem+json` (RFC 9457) with a stable `code` field (see [Errors](#errors)). |
| Versioning | `/v1` prefix. Within v1, changes are additive only: new optional fields, new enum values. Clients must ignore unknown fields and treat unknown enum values as `unknown`. |
| Schema | Served at `/openapi.json`. The canonical models live in the `findhub-contract` package (MIT), which both the gateway and the tracker import. |

## Endpoints

### `GET /v1/health`

Liveness and readiness in one call. Used by the Docker healthcheck and by the
tracker before each poll cycle.

`200` when `status` is `ok`, `503` otherwise (same body).

```json
{
  "status": "ok",
  "version": "0.1.0",
  "auth": { "state": "ok" },
  "push": { "connected": true, "last_message_at": "2026-12-19T13:58:10Z", "restarts": 0 }
}
```

| Field | Values |
|---|---|
| `status` | `ok` · `degraded` (push reconnecting, locates may time out) · `down` |
| `auth.state` | `ok` · `missing` (no secrets file) · `incomplete` (account token present, shared key missing) · `revoked` (Google rejected the account token) |
| `push.connected` | Whether the FCM listener is up. The gateway's watchdog restarts it when it dies; `restarts` counts that since start. |

`auth.state` other than `ok` means a person must re-run `findhub-auth` on the
host. The gateway never tries a browser flow itself.

### `GET /v1/devices`

Lists the devices on the account. Cached in the gateway for 5 minutes;
`?refresh=true` bypasses the cache.

`200`:

```json
{
  "devices": [
    {
      "id": "6553a2c1-0000-2b4f-9d1e-ac3eb14bd3a8",
      "name": "Keys",
      "type": "keys",
      "manufacturer": "Chipolo",
      "model": "ONE Point",
      "image_url": "https://…",
      "paired_at": "2025-04-02T09:12:00Z"
    }
  ]
}
```

| Field | Notes |
|---|---|
| `id` | Google's canonic device id. Stable; use it as the tracker's key. |
| `type` | Google's `SpotDeviceType` in lower case without the `DEVICE_TYPE_` prefix: `phone`, `keys`, `wallet`, `bag`, `headphones`, `watch`, `beacon`, `laptop`, `car`, `bike`, `dog`, `cat`, … and `unknown`. |
| `manufacturer`, `model`, `image_url`, `paired_at` | Optional; `null` when Google does not provide them. |

### `POST /v1/devices/{device_id}/locate`

Asks Google for the device's current location and waits for the answer (sends
the Nova request, waits for the FCM push, decrypts). Typically takes 5–30 s.

Request body (optional):

```json
{ "timeout_s": 65 }
```

`timeout_s`: 5–120, default 65 (the vendored code's own guard is 30 + 30 + 5 s).

`200`:

```json
{
  "device_id": "6553a2c1-0000-2b4f-9d1e-ac3eb14bd3a8",
  "requested_at": "2026-12-19T14:03:01Z",
  "completed_at": "2026-12-19T14:03:22Z",
  "reports": [
    {
      "observed_at": "2026-12-19T13:51:40Z",
      "latitude": 48.137154,
      "longitude": 11.576124,
      "altitude_m": 519.0,
      "accuracy_m": 18.0,
      "source": "network",
      "status": "crowdsourced",
      "semantic_label": null,
      "battery_pct": null
    }
  ]
}
```

| Field | Notes |
|---|---|
| `reports` | Every report Google returned, newest first. May be empty: the device answered but has no known location. That is a `200`, not an error. |
| `observed_at` | When the device was seen, from the report itself (not the request time). |
| `latitude`, `longitude` | `null` for `status: semantic` reports, which carry only a label such as "Home". |
| `altitude_m`, `accuracy_m` | Optional. |
| `source` | `own` (reported by the device itself, decrypted with the owner key) · `network` (seen by other phones) · `unknown` (fallback for values a newer gateway might add). |
| `status` | `last_known` · `crowdsourced` · `aggregated` · `semantic` · `unknown`. |
| `battery_pct` | Phones only, when Google includes it. Always `null` for tags. |

Behaviour:

- **Coalescing:** a locate for a device that already has one in flight joins it
  and gets the same result. No duplicate requests go to Google.
- **Concurrency cap:** at most `MAX_CONCURRENT_LOCATES` (default 4) locates for
  different devices run at once; the rest queue. Queue time counts against
  `timeout_s`.
- **No retries inside the gateway.** The caller decides when to try again.

## Errors

Every error is `application/problem+json`:

```json
{
  "type": "https://findhub.local/problems/locate_timeout",
  "title": "No location reply within 65 s",
  "status": 504,
  "code": "locate_timeout",
  "detail": "Google accepted the request but no push arrived."
}
```

| HTTP | `code` | Meaning | What the tracker should do |
|---|---|---|---|
| 401 | `unauthorized` | Missing or wrong bearer token. | Fix config; alert. |
| 404 | `device_not_found` | Unknown `device_id`. | Refresh the device list. |
| 422 | `invalid_request` | Bad body or parameter. | Bug; log. |
| 502 | `upstream_error` | Google's API returned an error. | Skip this device this cycle. |
| 503 | `auth_required` | `auth.state` is not `ok`. | Alert once; stop polling until health is `ok`. |
| 503 | `push_unavailable` | FCM listener is down; the watchdog is restarting it. | Skip this cycle. |
| 504 | `locate_timeout` | No push within `timeout_s`. | Skip this device this cycle; alert only if it repeats. |
| 500 | `decrypt_failed` | The reply could not be decrypted (e.g. key version mismatch). | Alert; usually needs re-auth. |
| 500 | `internal_error` | Anything else. | Log; skip this cycle. |

The gateway turns every failure of the vendored Google code into one of these
codes. No exception from it may escape as a crash, and no call may wait
without a bound.

## Out of scope for v1

- Play sound / stop sound (`POST /v1/devices/{id}/sound`) — easy to add later.
- Push or webhook delivery to the tracker. The tracker polls; the gateway stays
  stateless apart from its secrets and the push listener.
- History. The gateway keeps none.
