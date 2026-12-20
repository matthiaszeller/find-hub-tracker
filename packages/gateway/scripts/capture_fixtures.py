"""Capture real, anonymized fork output as test fixtures.

    uv run python packages/gateway/scripts/capture_fixtures.py --secrets data/secrets/secrets.json \
        [--locate NAME_OR_INDEX ...] [--out DIR] [--push-wait-s 30]

Run once on the host with real credentials (after a fork update or a Google-side change). It
opens the same session the gateway uses, lists devices from the fork decoder, starts the FCM
receiver, optionally locates the chosen devices, and writes ``devices.json``, ``locations.json``,
``push_health.json`` and ``manifest.json``. Raw data never touches disk: only the anonymized
result is written. Review the files before committing them.

Anonymizer (``anonymize_capture``): allowlist based, pure, importable by tests.

* Kept verbatim (scalars only): ``device_type``, ``manufacturer``, ``model``, ``name_from_model``,
  ``status``, ``status_code``, ``is_own_report``, ``is_network_report``, ``metadata_only``,
  ``accuracy``. They are enum-like or needed to test the mapping.
* Transformed: ids (``id``, ``device_id``, ``canonic_id``) become ``device-<n>``, the same real id
  everywhere; the device ``name`` becomes ``Device <n>``; ``semantic_name`` becomes
  ``Place <n>``; ``image_url``, ``pair_date`` and ``altitude`` (it hints at the region) become
  constants; ``last_seen`` is shifted so the
  earliest timestamp of the capture is 2026-01-01T00:00:00Z (gaps and int/float type kept);
  coordinates become a demo origin plus the offset from the capture's first coordinate row,
  capped at about 2 km, rounded to 4 decimals.
* Every other key keeps its name but its value becomes a type marker (``"<str>"``, ``"<int>"``,
  ``"<float>"``, ``"<bool>"``, ``"<bytes>"``, ``"<list>"``, ``"<dict>"``, ``"<none>"``);
  nested dicts and lists are recursed with the same rule. Unusual nested key names are replaced.
* Push health: keys and bool/number values are kept; entry-id keys other than ``""`` become
  ``entry-<n>``; strings are kept only if they are known status words or upper-case enum names;
  time-like numbers (above 1e9) become a constant.
"""

import argparse
import asyncio
import json
import logging
import re
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, TypeIs

SCRIPT_VERSION: Final = 1
GATEWAY_DIR: Final = Path(__file__).resolve().parents[1]
UPSTREAM_MD: Final = GATEWAY_DIR / "src" / "findhub_gateway" / "_vendor" / "gfmy" / "UPSTREAM.md"
FIXTURES_DIR: Final = GATEWAY_DIR / "tests" / "google" / "fixtures"

BASE_TIME: Final = 1767225600  # 2026-01-01T00:00:00Z
ORIGIN: Final = (48.137, 11.575)
MAX_OFFSET_DEG: Final = 0.018  # about 2 km of latitude
IMAGE_URL: Final = "https://example.invalid/device-image.png"
ALTITUDE_M: Final = 100  # replaces every real altitude (int/float type kept)

KEEP_KEYS: Final = frozenset(
    {
        "device_type",
        "manufacturer",
        "model",
        "name_from_model",
        "status",
        "status_code",
        "is_own_report",
        "is_network_report",
        "metadata_only",
        "accuracy",
    }
)
ID_KEYS: Final = frozenset({"id", "device_id", "canonic_id", "canonical_id"})
STATUS_WORDS: Final = frozenset(
    {"ok", "error", "running", "stopped", "started", "starting", "stopping", "connected"}
    | {"disconnected", "healthy", "unhealthy", "idle", "unknown", "none"}
)
_SAFE_KEY = re.compile(r"^[a-z_][a-z0-9_]{0,39}$")
_ENUM_NAME = re.compile(r"^[A-Z][A-Z0-9_]{0,23}$")

# Timeouts for every network step, in seconds.
OPEN_TIMEOUT_S: Final = 60
DEVICES_TIMEOUT_S: Final = 90
LOCATE_TIMEOUT_S: Final = 120
STOP_TIMEOUT_S: Final = 15

_LOGGER = logging.getLogger("capture_fixtures")


def out(msg: str = "") -> None:
    """Write a line to standard output."""
    sys.stdout.write(msg + "\n")


def pinned_tag(upstream: Path = UPSTREAM_MD) -> str:
    """The fork tag recorded in the vendored copy's ``UPSTREAM.md``."""
    match = re.search(r"^- Tag: `([^`]+)`", upstream.read_text(encoding="utf-8"), re.MULTILINE)
    if match is None:
        raise RuntimeError(f"no tag line in {upstream}")
    return match.group(1)


def type_marker(value: object) -> str:
    """``"<str>"``-style marker for a value's type."""
    if value is None:
        return "<none>"
    for kind, label in (
        (bool, "bool"),
        (int, "int"),
        (float, "float"),
        (str, "str"),
        (bytes | bytearray, "bytes"),
        (list | tuple | set | frozenset, "list"),
        (Mapping, "dict"),
    ):
        if isinstance(value, kind):
            return f"<{label}>"
    return "<other>"


def _is_number(value: object) -> TypeIs[int | float]:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _clamp(value: float) -> float:
    return max(-MAX_OFFSET_DEG, min(MAX_OFFSET_DEG, value))


def _first_coordinate(rows: list[Mapping[str, Any]]) -> tuple[float, float] | None:
    """Latitude and longitude of the first row that has both."""
    for row in rows:
        lat, lon = row.get("latitude"), row.get("longitude")
        if _is_number(lat) and _is_number(lon):
            return float(lat), float(lon)
    return None


class Anonymizer:
    """Stateful, deterministic anonymizer for one capture; see the module docstring."""

    def __init__(self, rows: list[Mapping[str, Any]]) -> None:
        """Prepare offsets from ``rows``: every device and location row of the capture."""
        self._ids: dict[str, str] = {}
        self._names: dict[str, str] = {}
        self._places: dict[str, str] = {}
        self._entries: dict[str, str] = {}
        stamps = [r["last_seen"] for r in rows if _is_number(r.get("last_seen"))]
        self._shift = (min(stamps) - BASE_TIME) if stamps else 0
        self._first = _first_coordinate(rows)

    def device_id(self, real: str) -> str:
        """Stable placeholder for a real id."""
        return self._ids.setdefault(real, f"device-{len(self._ids) + 1}")

    def row(self, row: Mapping[str, Any], *, device: bool) -> dict[str, Any]:
        """Anonymize one device row (``device=True``) or location row."""
        out_row: dict[str, Any] = {}
        raw_id = row.get("id")
        for key, value in row.items():
            if device and key == "name" and isinstance(value, str):
                out_row[key] = self._device_name(raw_id, value)
            else:
                out_row[key] = self._value(key, value)
        return out_row

    def _device_name(self, raw_id: object, name: str) -> str:
        if isinstance(raw_id, str):
            return f"Device {self.device_id(raw_id).removeprefix('device-')}"
        return self._names.setdefault(name, f"Device x{len(self._names) + 1}")

    def _value(self, key: str, value: Any) -> Any:
        if key in KEEP_KEYS and not isinstance(value, Mapping | list | tuple | set | bytes):
            return value
        if key in ID_KEYS and isinstance(value, str):
            return self.device_id(value)
        if key == "image_url" and isinstance(value, str):
            return IMAGE_URL
        if key == "altitude" and _is_number(value):
            return type(value)(ALTITUDE_M)
        if key == "pair_date" and _is_number(value):
            return type(value)(BASE_TIME)
        if key == "last_seen" and _is_number(value):
            return type(value)(value - self._shift)
        if key in ("latitude", "longitude") and _is_number(value):
            return self._coordinate(key, float(value))
        if key == "semantic_name" and isinstance(value, str):
            return self._places.setdefault(value, f"Place {len(self._places) + 1}")
        if (
            key in ("latitude", "longitude", "altitude", "last_seen", "semantic_name")
            and value is None
        ):
            return None
        return self._generic(value)

    def _coordinate(self, key: str, value: float) -> float:
        index = 0 if key == "latitude" else 1
        first = self._first[index] if self._first else value
        return round(ORIGIN[index] + _clamp(value - first), 4)

    def _generic(self, value: Any) -> Any:
        """Type-mark leaves, recursing into containers."""
        if isinstance(value, Mapping):
            return {
                (k if isinstance(k, str) and _SAFE_KEY.match(k) else "<key>"): self._value(
                    str(k), v
                )
                for k, v in value.items()
            }
        if isinstance(value, list | tuple | set | frozenset):
            return [self._generic(v) for v in value]
        return type_marker(value)

    def push_health(self, snapshot: Mapping[str, Any]) -> dict[str, Any]:
        """Anonymize one ``get_health_snapshots()`` dict."""
        result: dict[str, Any] = {}
        for entry, data in snapshot.items():
            name = (
                entry
                if entry == ""
                else self._entries.setdefault(entry, f"entry-{len(self._entries) + 1}")
            )
            result[name] = self._push_value(data)
        return result

    def _push_value(self, value: Any) -> Any:
        if isinstance(value, Mapping):
            return {
                (k if isinstance(k, str) and _SAFE_KEY.match(k) else "<key>"): self._push_value(v)
                for k, v in value.items()
            }
        if isinstance(value, list | tuple):
            return [self._push_value(v) for v in value]
        if value is None or isinstance(value, bool):
            return value
        if _is_number(value):
            return type(value)(BASE_TIME) if abs(value) > 1e9 else value
        if isinstance(value, str) and (value.lower() in STATUS_WORDS or _ENUM_NAME.match(value)):
            return value
        return type_marker(value)


def anonymize_capture(
    devices: Sequence[Mapping[str, Any]],
    locations: Mapping[str, Mapping[str, Any]],
    push_health: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    """Anonymize a whole capture.

    Args:
        devices: Raw device rows.
        locations: Real device id -> ``{"rows": [...], "push_seen": bool}``.
        push_health: Named raw ``get_health_snapshots()`` dicts, e.g. ``after_start``.

    Returns:
        ``{"devices": [...], "locations": {...}, "push_health": {...}}``, JSON-serializable.
    """
    all_rows = list(devices) + [r for loc in locations.values() for r in loc["rows"]]
    anon = Anonymizer(all_rows)
    out_devices = [anon.row(r, device=True) for r in devices]
    out_locations: dict[str, Any] = {}
    for real_id, loc in locations.items():
        out_locations[anon.device_id(real_id)] = {
            "push_seen": bool(loc.get("push_seen")),
            "rows": [anon.row(r, device=False) for r in loc["rows"]],
        }
    out_push = {
        name: anon.push_health(snap) if isinstance(snap, Mapping) else snap
        for name, snap in push_health.items()
    }
    return {"devices": out_devices, "locations": out_locations, "push_health": out_push}


def collect_keys(value: Any) -> list[str]:
    """Sorted dict keys seen anywhere in ``value`` (including nested)."""
    keys: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, Mapping):
            for k, v in node.items():
                keys.add(str(k))
                walk(v)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(value)
    return sorted(keys)


def build_files(anonymized: Mapping[str, Any], *, tag: str, captured_on: str) -> dict[str, Any]:
    """The four JSON documents to write, keyed by file name."""
    locations = anonymized["locations"]
    location_rows = sum(len(loc["rows"]) for loc in locations.values())
    files: dict[str, Any] = {
        "devices.json": anonymized["devices"],
        "locations.json": locations,
        "push_health.json": anonymized["push_health"],
    }
    files["manifest.json"] = {
        "fork_tag": tag,
        "captured_on": captured_on,
        "script_version": SCRIPT_VERSION,
        "counts": {
            "devices": len(anonymized["devices"]),
            "located_devices": len(locations),
            "location_rows": location_rows,
            "push_snapshots": len(anonymized["push_health"]),
        },
        "keys": {name: collect_keys(doc) for name, doc in files.items()},
    }
    return files


def write_files(directory: Path, files: Mapping[str, Any]) -> list[Path]:
    """Write the documents as pretty JSON; returns the paths."""
    directory.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    for name, doc in files.items():
        path = directory / name
        path.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        paths.append(path)
    return paths


# ------------------------------------------------------------------ live capture


def resolve_targets(rows: list[dict[str, Any]], wanted: list[str]) -> list[dict[str, Any]]:
    """Pick device rows by 0-based index or case-insensitive name; raises ``ValueError``."""
    picked: list[dict[str, Any]] = []
    for item in wanted:
        if item.isdigit() and int(item) < len(rows):
            picked.append(rows[int(item)])
            continue
        matches = [r for r in rows if str(r.get("name", "")).casefold() == item.casefold()]
        if not matches:
            raise ValueError(f"no device matches {item!r}")
        picked.append(matches[0])
    return picked


async def _wait_healthy(channel: Any, seconds: float) -> bool:
    """Poll the push channel until it reports healthy; ``False`` if ``seconds`` pass first."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + seconds
    while not channel.snapshot().healthy:
        if loop.time() >= deadline:
            return False
        await asyncio.sleep(1)
    return True


async def _locate_targets(
    session: Any, channel: Any, targets: list[dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    """Locate each target device; returns real id -> ``{"rows", "push_seen"}``."""
    from findhub_gateway.google.bootstrap import fork_module

    locate = fork_module("NovaApi.ExecuteAction.LocateTracker.location_request")
    located: dict[str, dict[str, Any]] = {}
    for row in targets:
        device_id = str(row["id"])
        channel.proxy.begin(device_id)
        async with asyncio.timeout(LOCATE_TIMEOUT_S):
            rows = await locate.get_location_data_for_device(
                device_id,
                str(row.get("name", "")),
                session=session.http,
                cache=session.cache,
                namespace="",
            )
        located[device_id] = {
            "rows": list(rows),
            "push_seen": channel.proxy.push_seen(device_id),
        }
        out(f"located one device: {len(rows)} rows")
    return located


async def _close(session: Any, channel: Any) -> None:
    """Stop the push channel (if started) and close the session; failures only warn."""
    if channel is not None:
        try:
            async with asyncio.timeout(STOP_TIMEOUT_S):
                await channel.stop()
        except Exception:
            _LOGGER.warning("stopping the push channel failed")
    try:
        async with asyncio.timeout(STOP_TIMEOUT_S):
            await session.close()
    except Exception:
        _LOGGER.warning("closing the session failed")


def _write_capture(
    directory: Path,
    tag: str,
    raw_devices: list[dict[str, Any]],
    raw_locations: dict[str, dict[str, Any]],
    health: dict[str, Any],
) -> None:
    """Anonymize the capture, write the files and print where they went."""
    anonymized = anonymize_capture(raw_devices, raw_locations, health)
    files = build_files(anonymized, tag=tag, captured_on=datetime.now(UTC).date().isoformat())
    paths = write_files(directory, files)
    out("wrote anonymized files:")
    for path in paths:
        out(f"  {path}")
    out("Review every file by eye before committing: nothing personal must remain.")


async def capture(args: argparse.Namespace) -> int:
    """Run the live capture and write the anonymized files."""
    from findhub_gateway.google.backend import fetch_device_rows
    from findhub_gateway.google.bootstrap import FORK_LOG_LEVEL
    from findhub_gateway.google.fcm import FcmPushChannel
    from findhub_gateway.google.session import GoogleSession

    tag = pinned_tag()
    session = GoogleSession(args.secrets, fork_log_level=FORK_LOG_LEVEL)
    channel: FcmPushChannel | None = None
    raw_devices: list[dict[str, Any]] = []
    health: dict[str, Any] = {}
    try:
        async with asyncio.timeout(OPEN_TIMEOUT_S):
            await session.open()
        async with asyncio.timeout(DEVICES_TIMEOUT_S):
            raw_devices = await fetch_device_rows(session.http, session.cache)
        out(f"{len(raw_devices)} device rows:")
        for index, row in enumerate(raw_devices):
            out(f"  [{index}] {row.get('name')!r}")

        try:
            targets = resolve_targets(raw_devices, args.locate)
        except ValueError as exc:
            out(f"error: {exc}")
            return 2

        channel = FcmPushChannel(session)
        async with asyncio.timeout(OPEN_TIMEOUT_S):
            await channel.start()
        health["after_start"] = _json_safe(channel.proxy.get_health_snapshots())
        became_healthy = await _wait_healthy(channel, args.push_wait_s)
        out(f"push healthy: {became_healthy}")

        raw_locations = await _locate_targets(session, channel, targets)
        health["at_end"] = _json_safe(channel.proxy.get_health_snapshots())
        health["became_healthy"] = became_healthy
    except Exception as exc:
        # Only the type name: messages could carry data.
        _LOGGER.error("capture failed: %s", type(exc).__name__)
        out(f"error: capture failed ({type(exc).__name__}); nothing written")
        return 1
    finally:
        await _close(session, channel)

    _write_capture(
        args.out or FIXTURES_DIR / f"fork-{tag}", tag, raw_devices, raw_locations, health
    )
    return 0


def _json_safe(value: Any) -> Any:
    """Deep copy that turns bytes and unknown objects into strings, so the dict is plain."""
    if isinstance(value, Mapping):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        return [_json_safe(v) for v in value]
    if value is None or isinstance(value, bool | int | float | str):
        return value
    return str(value)


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point."""
    ap = argparse.ArgumentParser(description="Capture anonymized fork output as test fixtures.")
    ap.add_argument("--secrets", type=Path, required=True, help="secrets.json of the gateway")
    ap.add_argument(
        "--locate", nargs="*", default=[], metavar="NAME_OR_INDEX", help="devices to locate"
    )
    ap.add_argument("--out", type=Path, help="output directory (default: fork-<tag> fixtures)")
    ap.add_argument("--push-wait-s", type=float, default=30, help="wait for healthy push")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.WARNING)
    return asyncio.run(capture(args))


if __name__ == "__main__":
    sys.exit(main())
